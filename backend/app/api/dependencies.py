from fastapi import Header, HTTPException
from firebase_admin import firestore
from app.services.firebase_auth import verify_firebase_token


async def get_current_user(authorization: str = Header(...)) -> dict:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or malformed token")

    token = authorization.split("Bearer ")[1]
    decoded = verify_firebase_token(token)

    user_doc = firestore.client().collection("users").document(decoded["uid"]).get()
    if not user_doc.exists or user_doc.to_dict().get("subscriptionActive") is not True:
        raise HTTPException(status_code=403, detail="Subscription inactive")

    return {
        "uid": decoded["uid"],
        "email": decoded.get("email"),
        "email_verified": decoded.get("email_verified", False),
    }
