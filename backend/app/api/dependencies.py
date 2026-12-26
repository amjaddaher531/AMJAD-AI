import logging

from fastapi import Header, HTTPException
from firebase_admin import firestore
from app.services.firebase_auth import verify_firebase_token

log = logging.getLogger("amjad.auth")


def get_current_user(authorization: str = Header(...)) -> dict:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or malformed token")

    token = authorization.split("Bearer ")[1]
    log.info("auth: verifying token")
    decoded = verify_firebase_token(token)
    log.info("auth: checking subscription")

    try:
        user_doc = firestore.client().collection("users").document(decoded["uid"]).get(retry=None, timeout=20)
    except Exception as e:
        log.error("auth: subscription check failed: %s: %s", type(e).__name__, str(e)[:500])
        raise HTTPException(status_code=503, detail="Could not check subscription")
    if not user_doc.exists or user_doc.to_dict().get("subscriptionActive") is not True:
        raise HTTPException(status_code=403, detail="Subscription inactive")

    log.info("auth: ok")
    return {
        "uid": decoded["uid"],
        "email": decoded.get("email"),
        "email_verified": decoded.get("email_verified", False),
    }
