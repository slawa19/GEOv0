from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, StrictInt

from app.schemas.participant import ParticipantPublic


class ChallengeRequest(BaseModel):
    pid: str


class ChallengeResponse(BaseModel):
    challenge: str
    expires_at: datetime


class DeviceInfo(BaseModel):
    platform: Optional[str] = None
    app_version: Optional[str] = None


class LoginRequest(BaseModel):
    pid: str
    challenge: str
    signature: str
    auth_version: StrictInt = Field(
        default=1, ge=1, le=2, json_schema_extra={"enum": [1, 2]}
    )
    device_info: Optional[DeviceInfo] = None


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = Field(default="Bearer", json_schema_extra={"example": "Bearer"})
    expires_in: int
    participant: ParticipantPublic
