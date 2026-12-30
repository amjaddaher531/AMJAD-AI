"""Chest X-ray coding: Amjad Engine first, AI (Claude, then Gemini) only if it says 'unknown'."""
import logging, os
import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from app.api.dependencies import get_current_user
from app.services.ai_client import generate_structured

router = APIRouter()
log = logging.getLogger("amjad.code")


class Req(BaseModel):
    views: int = Field(ge=1, le=4)
    symptoms: list[str] = Field(default_factory=list, max_length=10)
    impression: str = Field(min_length=1, max_length=600)  # "normal" or the report text
    other: str = Field("", max_length=200)                 # symptom not in the list


class Code(BaseModel):
    code: str
    reason: str


class Coding(BaseModel):
    cpt: list[Code]
    icd10: list[Code]


async def ask_engine(req: Req) -> dict:
    url, key = os.getenv("ENGINE_URL", ""), os.getenv("ENGINE_KEY", "")
    if not url or not key:
        return {"status": "unknown", "reason": "engine not configured"}
    try:
        # Long timeout: the free engine service sleeps when idle.
        async with httpx.AsyncClient(timeout=75) as c:
            r = await c.post(url.rstrip("/") + "/code/chest", headers={"x-api-key": key},
                             json={"views": req.views, "impression": req.impression,
                                   "symptoms": req.symptoms + ([req.other] if req.other else [])})
        r.raise_for_status()
        return r.json()
    except Exception as e:  # noqa: BLE001
        log.error("engine failed: %s: %s", type(e).__name__, str(e)[:300])
        return {"status": "unknown", "reason": "engine unreachable"}


@router.post("/api/code/chest")
async def code_chest(req: Req, user: dict = Depends(get_current_user)):
    result = await ask_engine(req)
    if result.get("status") == "coded":
        return result
    try:
        ai = await generate_structured(
            "You are an outpatient radiology medical coder (ICD-10-CM and CPT). "
            "Never code uncertain diagnoses such as 'rule out', 'possible' or 'suspected': "
            "code the documented symptoms instead.",
            f"Chest X-ray, {req.views} view(s) (4 means 4 or more).\n"
            f"Symptoms: {', '.join(req.symptoms + [req.other]).strip(', ') or 'none given'}\n"
            f"Impression: {req.impression}",
            Coding, max_tokens=1500)
    except Exception as e:  # noqa: BLE001
        log.error("AI fallback failed: %s: %s", type(e).__name__, str(e)[:300])
        raise HTTPException(502, "The engine does not know this case and the AI is unavailable")
    return {"status": "coded", "source": "ai", "engine_reason": result.get("reason"), **ai.model_dump()}
