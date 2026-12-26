"""
Human Review Workflow API: coders approve/reject/modify AI code suggestions.
Every modify/reject is recorded via Agent 9 as a correction for the
continuous-learning knowledge base and quality dashboard.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user
from app.db.database import get_session
from app.db.models import Case
from app.models.schemas import CorrectionRecord, QualityReport
from app.agents.agent9_learning import record_correction, build_quality_report

router = APIRouter(prefix="/api/feedback", tags=["feedback"])


@router.post("/correction", response_model=CorrectionRecord)
async def submit_correction(
    record: CorrectionRecord,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(get_current_user),
):
    """
    Coder action on a code: reject, modify, or add a comment. `human_correction`
    holds the corrected value (or 'REJECTED' / a free-text comment); official
    coding guideline logic is never altered by this endpoint — it only feeds
    the learning knowledge base.
    """
    case = await session.get(Case, record.case_id)
    if not case or case.owner_uid != current_user["uid"]:
        raise HTTPException(404, "Case not found.")
    return await record_correction(session, record)


@router.get("/quality-report", response_model=QualityReport)
async def quality_report(
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(get_current_user),
):
    return await build_quality_report(session, current_user["uid"])
