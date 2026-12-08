"""Ticket 247: the buyer's drop-off code is kept, and a delivery with no courier is closed."""
import pytest

from app_base.modules.catalog.domain.entities import Product, ProductStatus
from app_base.modules.catalog.infra.repositories import InMemoryProductRepository
from app_base.modules.claims.infra.repositories import InMemoryClaimRepository
from app_base.modules.delivery.application.use_cases import DeliveryService
from app_base.modules.delivery.domain.entities import DeliveryStatus
from app_base.modules.delivery.infra.repositories import InMemoryDeliveryRepository
from app_base.modules.finance.application.use_cases import FinanceService
from app_base.modules.orders.application.services import OrderService
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.orders.infra.repositories import InMemoryOrderRepository


class Sender:
    def __init__(self, with_pins=True):
        self.with_pins = with_pins

    async def create_delivery(self, command, payload):
        response = {"delivery": {"id": "del-1", "status": "created"}}
        if self.with_pins:
            response["pins"] = {"pickup_pin": "1111", "delivery_pin": "4242"}
        return response


async def _ready_order(repo):
    order = Order("o1", "s1", "c1", 1000, fulfillment_status=FulfillmentStatus.READY_FOR_PICKUP,
                  payment_status=PaymentStatus.HELD)
    order.metadata["delivery_request"] = {"customer_user_id": "buyer-1"}
    await repo.create(order)


@pytest.mark.asyncio
async def test_delivery_pin_from_creation_is_stored_as_dropoff_code_and_survives_events():
    repo = InMemoryOrderRepository()
    await _ready_order(repo)
    service = DeliveryService(InMemoryDeliveryRepository(), Sender(), OrderService(repo, []))
    projection = await service.request_for_order("o1")
    assert projection.dropoff_code == "4242"
    await service.apply_event("o1", "delivery.picked_up", {"delivery_id": "del-1"})
    stored = await service.apply_event("o1", "delivery.in_transit", {"delivery_id": "del-1"})
    assert stored.dropoff_code == "4242"


@pytest.mark.asyncio
async def test_creation_without_pins_keeps_dropoff_code_empty():
    repo = InMemoryOrderRepository()
    await _ready_order(repo)
    service = DeliveryService(InMemoryDeliveryRepository(), Sender(with_pins=False), OrderService(repo, []))
    assert (await service.request_for_order("o1")).dropoff_code is None


@pytest.mark.asyncio
@pytest.mark.parametrize("event,status", [
    ("delivery.no_courier_found", DeliveryStatus.NO_COURIER_FOUND),
    ("delivery.cancelled", DeliveryStatus.CANCELLED),
])
async def test_closed_delivery_events_are_accepted(event, status):
    repo = InMemoryOrderRepository()
    await _ready_order(repo)
    service = DeliveryService(InMemoryDeliveryRepository(), Sender(), OrderService(repo, []))
    await service.request_for_order("o1")
    projection = await service.apply_event("o1", event, {"delivery_id": "del-1"})
    assert projection.status == status
    assert (await repo.get("o1")).fulfillment_status == FulfillmentStatus.READY_FOR_PICKUP


class Financial:
    def __init__(self):
        self.refunds = []

    async def refund(self, payment_intent_id, amount_minor, idempotency_key):
        self.refunds.append((payment_intent_id, amount_minor, idempotency_key))


class FailingDelivery:
    async def cancel_delivery(self, delivery_id, idempotency_key):
        raise AssertionError("the closed delivery must not be cancelled again")


@pytest.mark.asyncio
async def test_no_courier_cancels_order_restores_stock_and_refunds_without_cancelling_delivery():
    repo = InMemoryOrderRepository()
    await _ready_order(repo)
    order = await repo.get("o1")
    order.delivery_id = "del-1"
    order.metadata["lines"] = [{"product_id": "p1", "quantity": 1}]
    await repo.save(order)
    products = InMemoryProductRepository()
    await products.save(Product("p1", "s1", "Item", "", 100, "XOF", 4, "misc", [], ProductStatus.PUBLISHED))
    financial = Financial()
    service = FinanceService(OrderService(repo, []), InMemoryClaimRepository(), financial,
                             products=products, delivery=FailingDelivery())
    result = await service.cancel_after_delivery_closed("o1", "no_courier_found")
    assert result.fulfillment_status == FulfillmentStatus.CANCELLED
    assert result.payment_status == PaymentStatus.REFUND_PENDING
    assert financial.refunds and financial.refunds[0][1] == 1000
    assert (await products.get("p1")).stock == 5
