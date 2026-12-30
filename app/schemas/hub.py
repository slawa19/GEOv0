from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema


class HubDescriptor(BaseModel):
    # Validate without transforming signed values (including the original URLs).
    model_config = ConfigDict(extra="forbid", strict=True)

    domain: Annotated[
        Literal["geo-hub-descriptor-v1"],
        WithJsonSchema({"type": "string", "enum": ["geo-hub-descriptor-v1"]}),
    ]
    hub_id: str
    revision: int = Field(ge=1)
    ledger_epoch: int = Field(ge=1)
    api_endpoints: list[str] = Field(min_length=1, max_length=8)
    issued_at: int
    expires_at: int


class SignedHubDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    descriptor: HubDescriptor
    root_sig_b64: str


class HubInfo(BaseModel):
    hub_id: str
    display_name: str
    api_version: Annotated[
        Literal["1"], WithJsonSchema({"type": "string", "enum": ["1"]})
    ]
    active_equivalents: list[str]
    auth_v2_required: bool
    ledger_epoch: int
    hub_descriptor: SignedHubDescriptor | None
