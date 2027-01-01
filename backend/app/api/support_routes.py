from fastapi import APIRouter

from app.settings import settings

router = APIRouter(prefix="/api/v1/support", tags=["support and services"])


@router.get("")
def get_support_info():
    return {"support_email": settings.support_email.strip()}
