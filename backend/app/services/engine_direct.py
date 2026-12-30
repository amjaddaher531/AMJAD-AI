"""Whole case on Amjad Engine with no AI. Strict: one word it does not know and the case goes to the AI."""
import logging, os, re
import httpx
from app.models.schemas import *  # noqa: F403
from app.services.intake_form import form_text, add_identifiers

log = logging.getLogger("amjad.direct")
# Missing any of these lowers the documentation completeness score.
EXPECTED = ("patient_name", "age", "gender", "coverage", "service_provider", "service_date")


async def run_direct(files, case_id: str, form: dict):
    """The engine reads and codes the case. None means: use the AI pipeline."""
    url, key = os.getenv("ENGINE_URL", "").rstrip("/"), os.getenv("ENGINE_KEY", "")
    dept = str(form.get("department") or "").strip().lower()
    if not url or not key or (dept and dept not in ("radiology", "x-ray", "xray")) or any(not f.text.strip() for f in files):
        return None
    lines = form.get("procedures") or []
    body = {
        "texts": [t for t in [str(form.get("case_notes") or ""), *[f.text for f in files]] if t.strip()],
        "procedure_codes": [c for x in lines if (c := str(x.get("procedure_code") or "").strip())],
        "procedure_descriptions": [d for x in lines if (d := str(x.get("description") or "").strip())],
    }
    try:
        async with httpx.AsyncClient(timeout=75) as c:
            r = await c.post(url + "/read", headers={"x-api-key": key}, json=body)
            data = r.raise_for_status().json()
    except Exception as e:  # noqa: BLE001
        log.error("engine failed: %s: %s", type(e).__name__, str(e)[:300])
        return None
    if data.get("status") != "coded":
        log.info("engine passed the case on: %s", str(data.get("reason"))[:100].split(":")[0])
        return None

    missing = [k.replace("_", " ") for k in EXPECTED if not str(form.get(k) or "").strip()]
    score = max(40, 100 - 5 * len(missing) - (0 if files else 15) - (10 if data["uncertain"] else 0)
                - (5 if data["finding"] else 0))

    typed = form_text(form)
    docs = [IntakeDocument(filename=f.filename, document_type="Uploaded file", page_count=f.page_count,
                           extracted_text=f.text, ocr_used=f.ocr_used, ocr_confidence=f.ocr_confidence) for f in files]
    if typed:
        docs.insert(0, IntakeDocument(filename="Intake form", document_type="Intake Form", extracted_text=typed))
    info = ClinicalExtraction(intake_form=typed or None, patient_sex=form.get("gender") or None,
                              provider_name=form.get("service_provider") or None,
                              visit_date=form.get("service_date") or None,
                              procedures_mentioned=[f"Chest X-ray, {data['views']} view(s)"],
                              diagnoses_mentioned=[i["reason"].replace("_", " ") for i in data["icd10"]])

    def entry(i, kind):
        label = i["reason"].replace("_", " ")
        return CodeEntry(code=i["code"], code_type=kind, description=label, reason="Amjad Engine rule",
                         supporting_evidence=label, confidence_score=score)

    coding = CodingResult(cpt=[entry(i, "CPT") for i in data["cpt"]], icd10=[entry(i, "ICD-10-CM") for i in data["icd10"]])
    billing = BillingResult(primary_diagnosis=coding.icd10[0].code,
                            secondary_diagnoses=[c.code for c in coding.icd10[1:]],
                            procedure_lines=[ProcedureLine(cpt_or_hcpcs=c.code, description=c.description) for c in coding.cpt],
                            claim_readiness="NEEDS REVIEW")
    notes = (["Missing in the form: " + ", ".join(missing)] if missing else []) + \
            ([] if files else ["No supporting document uploaded: the codes rest on the typed form only."]) + \
            (["Uncertain diagnosis not coded (symptoms coded instead): " + ", ".join(data["uncertain"])] if data["uncertain"] else [])
    compliance = ComplianceResult(issues=[ComplianceIssue(category="Documentation", severity=RiskLevel.MEDIUM,
                                  description=n, recommendation="Complete before submission.") for n in notes])
    audit = AuditResult(independent_coding=CodingResult(), audit_summary="No independent AI audit was run.")
    evidence = EvidenceResult(links=[EvidenceLink(code=c.code, document_source=docs[0].filename,
                              quoted_finding=c.supporting_evidence, justification=c.reason,
                              confidence_score=score) for c in coding.cpt + coding.icd10])
    add_identifiers(info, form)
    report = FinalReport(case_id=case_id, executive_summary=f"Coded by Amjad Engine without AI. Documentation completeness {score}%. Needs human review.",
                         patient_info=info, diagnosis_table=coding.icd10, procedure_table=coding.cpt,
                         hcpcs_table=[], modifier_table=[], billing_summary=billing,
                         medical_necessity_review="Not assessed automatically.",
                         documentation_review=" ".join(notes) or "Not assessed automatically.",
                         compliance_review=compliance, denial_risks=[], audit_result=audit, confidence_score=score,
                         recommendations=["Have a coder confirm the codes before submission."],
                         final_status=FinalStatus.MANUAL_REVIEW)
    timeline = [AgentTimelineEvent(agent="Agent 3: Medical Coding", status="complete",
                                   message=f"Generated {len(coding.cpt + coding.icd10)} code(s) by Amjad Engine.")]
    return PipelineResult(case_id=case_id, timeline=timeline, intake=IntakeResult(documents=docs, merged_text=typed),
                          extraction=info, coding=coding, billing=billing, compliance=compliance,
                          audit=audit, evidence=evidence, final_report=report)
