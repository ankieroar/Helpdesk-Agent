from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Intent = Literal[
    "order_status",
    "stock_check",
    "policy_question",
    "return_request",
    "refund_request",
    "unknown",
]
ORDER_ID_PATTERN = r"TM[0-9]{4}"
PHONE_PATTERN = r"0[0-9]{9}"


class IntentResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    intent: Intent
    order_id: Annotated[str, Field(pattern=rf"^{ORDER_ID_PATTERN}$")] | None
    phone: Annotated[str, Field(pattern=rf"^{PHONE_PATTERN}$")] | None

    @field_validator("order_id", "phone", mode="before")
    @classmethod
    def normalize_fields(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value
