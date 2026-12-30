import logging, os
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from app.api.dependencies import get_current_user
from app.services.ai_client import read_image

router = APIRouter()
log = logging.getLogger("xray")

PROMPT = """You assist a radiographer with an educational chest radiograph. Plain text, no markdown.
Views: {views}. Clinical indication: {ind}.
Sections: IMAGE QUALITY (verdict, projection, rotation, inspiration, exposure, side marker, external objects incl. shoulders),
FINDINGS (airway, mediastinum, heart, hila, lungs, pleura, diaphragm, bones), IMPRESSION,
CODING (CPT {cpt}; ICD-10-CM from the indication only, never from image findings).
Report only what is clearly visible; do not overcall. Describe densities as whiter or darker. Say 'cannot assess' when unsure.
If it is not a chest radiograph, say so and stop."""

class Req(BaseModel):
    image: str = Field(max_length=6_000_000)
    views: int = Field(ge=1, le=4)
    indication: str = Field("", max_length=300)

@router.post("/api/xray")
async def xray(req: Req, user: dict = Depends(get_current_user)):
    prompt = PROMPT.format(views=req.views, ind=req.indication or "not given", cpt=71044 + req.views)
    try:
        report, source = await read_image(prompt, req.image, os.getenv("XRAY_MODEL", "claude-sonnet-5-6"))
    except Exception as e:  # noqa: BLE001
        log.error("xray failed: %s: %s", type(e).__name__, str(e)[:500])
        raise HTTPException(502, "model error")
    return {"report": report, "source": source}
