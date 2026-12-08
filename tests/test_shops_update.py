import pytest
from pydantic import ValidationError

from app_base.core.errors import ForbiddenError
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.infra.repositories import InMemoryShopRepository
from app_base.modules.shops.presentation.schemas import UpdateShopRequest


@pytest.mark.anyio
async def test_owner_can_update_shop_details():
    repository = InMemoryShopRepository()
    service = ShopService(repository)
    shop = await service.create("seller-1", "Original", "Old address", 3.8, 11.5)

    updated = await service.update(
        shop.id,
        "seller-1",
        name="Updated shop",
        pickup_address="New address",
        pickup_latitude=5.3,
        pickup_longitude=-4.0,
    )

    assert updated.name == "Updated shop"
    assert updated.pickup_address == "New address"
    assert updated.pickup_latitude == 5.3
    assert updated.pickup_longitude == -4.0


@pytest.mark.anyio
async def test_shop_update_rejects_non_owner():
    repository = InMemoryShopRepository()
    service = ShopService(repository)
    shop = await service.create("seller-1", "Shop", "Address", 3.8, 11.5)

    with pytest.raises(ForbiddenError, match="shop does not belong to actor"):
        await service.update(shop.id, "seller-2", name="Hijacked")


def test_shop_update_requires_at_least_one_field_and_valid_coordinates():
    with pytest.raises(ValidationError):
        UpdateShopRequest()
    with pytest.raises(ValidationError):
        UpdateShopRequest(pickup_latitude=91)
