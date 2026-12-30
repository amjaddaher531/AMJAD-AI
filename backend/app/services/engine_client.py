"""Lets Amjad Engine code clear chest X-ray cases. Returns None when the AI should code instead."""
import logging, os, re
import httpx
from pydantic import BaseModel, Field
from app.models.schemas import CodeEntry, CodingResult
from app.services.ai_client import generate_structured

log = logging.getLogger("amjad.engine")
CHEST = re.compile(r"chest|cxr|7104[5-8]", re.I)


class _Facts(BaseModel):
    only_chest_xray: bool = False      # the whole encounter is one chest X-ray, nothing else billable
    views: int | None = None
    symptoms: list[str] = Field(default_factory=list)
    result_normal: bool = False        # report clearly says normal / no acute abnormality
    conflicts: list[str] = Field(default_factory=list)


async def code_with_engine(text: str) -> tuple[CodingResult | None, list[str]]:
    url, key = os.getenv("ENGINE_URL", "").rstrip("/"), os.getenv("ENGINE_KEY", "")
    if not url or not key or not CHEST.search(text):
        return None, []
    try:
        async with httpx.AsyncClient(timeout=75) as c:
            known = list((await c.get(url + "/symptoms")).raise_for_status().json())
            facts = await generate_structured(
                "Read the documentation and report facts only. Do not code. "
                f"For symptoms use these keys: {', '.join(known)}. A symptom with no matching key: "
                "write it in your own words. Leave out denied symptoms. Use acute_cough or "
                "chronic_cough only if a provider wrote those words. List contradictions "
                "between documents or fields (for example different view counts) in conflicts.",
                text[:20000], _Facts, max_tokens=800)
            if not (facts.only_chest_xray and facts.views and facts.result_normal) or facts.conflicts:
                return None, facts.conflicts
            r = await c.post(url + "/code/chest", headers={"x-api-key": key},
                             json={"views": facts.views, "symptoms": facts.symptoms, "impression": "normal"})
            data = r.raise_for_status().json()
    except Exception as e:  # noqa: BLE001
        log.error("engine step failed: %s: %s", type(e).__name__, str(e)[:300])
        return None, []
    if data.get("status") != "coded":
        return None, []

    def entry(item, kind, description):
        return CodeEntry(code=item["code"], code_type=kind, description=description, reason="Amjad Engine rule",
                         supporting_evidence=item["reason"], confidence_score=90)

    return CodingResult(
        cpt=[entry(i, "CPT", i["reason"]) for i in data["cpt"]],
        icd10=[entry(i, "ICD-10-CM", i["reason"].replace("_", " ")) for i in data["icd10"]]), []
