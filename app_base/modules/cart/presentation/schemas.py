from pydantic import BaseModel, Field


class AddCartLineRequest(BaseModel):
    product_id: str
    quantity: int = Field(gt=0)


class SetCartLineQuantityRequest(BaseModel):
    quantity: int = Field(gt=0)


class MergeCartLine(BaseModel):
    product_id: str = Field(min_length=1, max_length=200)
    quantity: int = Field(gt=0, le=1000)


class MergeCartRequest(BaseModel):
    lines: list[MergeCartLine] = Field(max_length=50)
    # The random id the app created at first launch. Reserved: it will link what the visitor did before logging in
    # to the account (usage events, step E3); the merge itself does not need it.
    anonymous_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")
