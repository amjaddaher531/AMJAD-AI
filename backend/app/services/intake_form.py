"""Turns the RCM intake form into text the agents can read. Identifiers never go to the AI from here."""
import json

# Order matters: the clinical fields come first.
LABELS = {
    "case_notes": "Case description / notes for coding",
    "age": "Age", "gender": "Gender", "service_date": "Service date",
    "department": "Department", "place_of_service": "Place of service",
    "visit_account": "Visit account", "coverage": "Coverage",
    "service_provider": "Service provider", "billing_provider": "Billing provider",
    "bill_area": "Bill area",
    "amount_requested": "Amount requested (AED, billing only, not coding evidence)",
}
LINE_LABELS = {"procedure_code": "code", "description": "description", "service_date": "date",
               "service_provider": "provider", "bill_area": "bill area"}


def parse_form(case_form: str | None) -> dict:
    try:
        form = json.loads(case_form or "{}")
    except json.JSONDecodeError:
        return {}
    return form if isinstance(form, dict) else {}


def form_text(form: dict) -> str:
    out = [f"{label}: {str(form[k]).strip()}" for k, label in LABELS.items() if str(form.get(k) or "").strip()]
    for i, line in enumerate(form.get("procedures") or [], 1):
        parts = [f"{label} {str(line[k]).strip()}" for k, label in LINE_LABELS.items() if str(line.get(k) or "").strip()]
        if parts:
            out.append(f"Procedure line {i}: " + "; ".join(parts))
    return "\n".join(out)


def add_identifiers(info, form: dict) -> None:
    """Fill the report from the form, after all AI calls are done."""
    if form.get("patient_name"):
        info.patient_name = form["patient_name"]
    extra = [f"{label}: {form[k]}" for k, label in
             (("patient_file_number", "File no."), ("guarantor", "Guarantor"), ("case_reference", "Case ref."),
              ("attachment_link", "Attachment link (not opened)")) if form.get(k)]
    if extra:
        info.intake_form = "\n".join(filter(None, [info.intake_form, *extra]))
