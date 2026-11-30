from pydantic import BaseModel, Field, model_validator


class CreateShopRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    pickup_address: str = Field(min_length=1, max_length=500)
    pickup_latitude: float
    pickup_longitude: float


class UpdateShopRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    pickup_address: str | None = Field(default=None, min_length=1, max_length=500)
    pickup_latitude: float | None = Field(default=None, ge=-90, le=90)
    pickup_longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def require_a_change(self) -> "UpdateShopRequest":
        if not any(getattr(self, field_name) is not None for field_name in self.model_fields_set):
            raise ValueError("at least one shop field must be provided")
        return self
