"""Local license activation and device identity endpoints. No purchase or support data leaves this app."""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.services import licensing

router = APIRouter(prefix="/api/v1/license", tags=["local license"])


class ActivateLicenseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=20, max_length=12000)


@router.get("")
def get_license_status():
    return licensing.license_status()


@router.post("/activate")
def activate_license(payload: ActivateLicenseBody):
    return licensing.activate(payload.token)


@router.delete("")
def deactivate_license():
    return licensing.deactivate()
