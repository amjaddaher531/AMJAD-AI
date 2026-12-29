import os, secrets
import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

router = APIRouter()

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
async def xray(req: Req, x_access_code: str = Header("")):
    code = os.getenv("XRAY_CODE", "")
    if not code or not secrets.compare_digest(x_access_code.encode(), code.encode()):
        raise HTTPException(401)
    prompt = PROMPT.format(views=req.views, ind=req.indication or "not given", cpt=71044 + req.views)
    async with httpx.AsyncClient(timeout=90) as c:
        r = await c.post("https://api.anthropic.com/v1/messages",
            headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
            json={"model": os.getenv("XRAY_MODEL", "claude-sonnet-5-6"), "max_tokens": 4000,
                  "messages": [{"role": "user", "content": [
                      {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": req.image}},
                      {"type": "text", "text": prompt}]}]})
    if r.status_code != 200:
        raise HTTPException(502, "model error")
    return {"report": "".join(b.get("text", "") for b in r.json()["content"])}
