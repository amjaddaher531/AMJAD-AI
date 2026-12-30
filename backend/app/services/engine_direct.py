"""Whole case on Amjad Engine with no AI. Strict: one word it does not know and the case goes to the AI."""
import logging, os, re
import httpx
from app.models.schemas import *  # noqa: F403
from app.services.intake_form import form_text, add_identifiers

log = logging.getLogger("amjad.direct")
SYMPTOMS = {
    "cough": "cough", "acute cough": "acute_cough", "chronic cough": "chronic_cough", "fever": "fever",
    "shortness of breath": "shortness_of_breath", "dyspnea": "shortness_of_breath",
    "wheezing": "wheezing", "wheeze": "wheezing", "chest pain": "chest_pain", "hemoptysis": "hemoptysis",
    "tb screening": "tb_screening",
}
NUMBERS = {"1": 1, "2": 2, "3": 3, "4": 4, "one": 1, "two": 2, "three": 3, "four": 4}
N = r"(1|2|3|4|one|two|three|four)[ -]?views?"
CHEST = r"(?:chest (?:x-?ray|radiograph)|cxr)"
EXAM = re.compile(rf"(?:{CHEST}[, ]*\(?{N}\)?|{N}[, ]*{CHEST})$")
NORMAL = re.compile(r"(?:impression ?: ?(?:normal|no acute(?: cardiopulmonary)? (?:abnormality|findings?))"
                    r"|no acute cardiopulmonary (?:abnormality|findings?))$")


def parse(text: str) -> dict:
    """{'views', 'symptoms', 'normal'} from known sentences only; raises ValueError on anything else."""
    found = {"views": set(), "symptoms": [], "normal": False}
    for part in re.split(r"[.;\n]+", text.lower()):
        part = " ".join(part.split())
        if not part:
            continue
        if m := EXAM.match(part):
            found["views"].add(NUMBERS[m.group(1) or m.group(2)])
        elif NORMAL.match(part):
            found["normal"] = True
        else:
            part = re.sub(r"^(?:indication|symptoms|clinical indication) ?: ?", "", part)
            part = re.sub(r" for \d+ (?:days?|weeks?|months?)$", "", part)
            words = [w for w in re.split(r" ?(?:,| and |&|\+) ?", part) if w]
            if not words or any(w not in SYMPTOMS for w in words):
                raise ValueError(part)
            found["symptoms"] += [SYMPTOMS[w] for w in words]
    return found


def read_case(form: dict, texts: list[str]) -> dict | None:
    """One agreed set of facts from the form and every file, or None."""
    dept = str(form.get("department") or "").strip().lower()
    if dept and dept not in ("radiology", "x-ray", "xray"):
        return None
    codes, extra = [], []
    for line in form.get("procedures") or []:
        if code := str(line.get("procedure_code") or "").strip():
            codes.append(code)
        if desc := str(line.get("description") or "").strip():
            extra.append(desc)
    try:
        parts = [parse(t) for t in [str(form.get("case_notes") or ""), *texts] if t.strip()]
        for desc in extra:  # a procedure description may only name the chest X-ray
            if not re.fullmatch(rf"{CHEST}(?:[, ]*{N})?", desc.lower().rstrip(".")):
                return None
    except ValueError:
        return None
    views = set().union(*[p["views"] for p in parts]) if parts else set()
    symptoms = list(dict.fromkeys(s for p in parts for s in p["symptoms"]))
    if len(views) != 1 or not symptoms or not any(p["normal"] for p in parts):
        return None
    v = views.pop()
    if len(codes) > 1 or any(c != str(71044 + v) for c in codes):
        return None
    return {"views": v, "symptoms": symptoms, "impression": "normal"}


async def run_direct(files, case_id: str, form: dict):
    url, key = os.getenv("ENGINE_URL", "").rstrip("/"), os.getenv("ENGINE_KEY", "")
    facts = read_case(form, [f.text for f in files]) if url and key else None
    if not facts or any(not f.text.strip() for f in files):
        return None
    try:
        async with httpx.AsyncClient(timeout=75) as c:
            r = await c.post(url + "/code/chest", headers={"x-api-key": key}, json=facts)
            data = r.raise_for_status().json()
    except Exception as e:  # noqa: BLE001
        log.error("engine failed: %s: %s", type(e).__name__, str(e)[:300])
        return None
    if data.get("status") != "coded":
        return None

    typed = form_text(form)
    docs = [IntakeDocument(filename=f.filename, document_type="Uploaded file", page_count=f.page_count,
                           extracted_text=f.text, ocr_used=f.ocr_used, ocr_confidence=f.ocr_confidence) for f in files]
    if typed:
        docs.insert(0, IntakeDocument(filename="Intake form", document_type="Intake Form", extracted_text=typed))
    info = ClinicalExtraction(intake_form=typed or None, patient_sex=form.get("gender") or None,
                              provider_name=form.get("service_provider") or None,
                              visit_date=form.get("service_date") or None,
                              procedures_mentioned=[f"Chest X-ray, {facts['views']} view(s)"],
                              diagnoses_mentioned=[s.replace("_", " ") for s in facts["symptoms"]])

    def entry(i, kind):
        label = i["reason"].replace("_", " ")
        return CodeEntry(code=i["code"], code_type=kind, description=label, reason="Amjad Engine rule",
                         supporting_evidence=label, confidence_score=90)

    coding = CodingResult(cpt=[entry(i, "CPT") for i in data["cpt"]], icd10=[entry(i, "ICD-10-CM") for i in data["icd10"]])
    billing = BillingResult(primary_diagnosis=coding.icd10[0].code,
                            secondary_diagnoses=[c.code for c in coding.icd10[1:]],
                            procedure_lines=[ProcedureLine(cpt_or_hcpcs=c.code, description=c.description) for c in coding.cpt],
                            claim_readiness="NEEDS REVIEW")
    missing = [k.replace("_", " ") for k in ("coverage", "service_provider", "service_date") if not form.get(k)]
    notes = (["Missing in the form: " + ", ".join(missing)] if missing else []) + \
            ([] if files else ["No supporting document uploaded: the codes rest on the typed form only."])
    compliance = ComplianceResult(issues=[ComplianceIssue(category="Documentation", severity=RiskLevel.MEDIUM,
                                  description=n, recommendation="Complete before submission.") for n in notes])
    audit = AuditResult(independent_coding=CodingResult(), audit_summary="No independent AI audit was run.")
    evidence = EvidenceResult(links=[EvidenceLink(code=c.code, document_source=docs[0].filename,
                              quoted_finding=c.supporting_evidence, justification=c.reason,
                              confidence_score=90) for c in coding.cpt + coding.icd10])
    add_identifiers(info, form)
    report = FinalReport(case_id=case_id, executive_summary="Coded by Amjad Engine without AI. Needs human review.",
                         patient_info=info, diagnosis_table=coding.icd10, procedure_table=coding.cpt,
                         hcpcs_table=[], modifier_table=[], billing_summary=billing,
                         medical_necessity_review="Not assessed automatically.",
                         documentation_review=" ".join(notes) or "Not assessed automatically.",
                         compliance_review=compliance, denial_risks=[], audit_result=audit, confidence_score=90,
                         recommendations=["Have a coder confirm the codes before submission."],
                         final_status=FinalStatus.MANUAL_REVIEW)
    timeline = [AgentTimelineEvent(agent="Agent 3: Medical Coding", status="complete",
                                   message=f"Generated {len(coding.cpt + coding.icd10)} code(s) by Amjad Engine.")]
    return PipelineResult(case_id=case_id, timeline=timeline, intake=IntakeResult(documents=docs, merged_text=typed),
                          extraction=info, coding=coding, billing=billing, compliance=compliance,
                          audit=audit, evidence=evidence, final_report=report)
