"""Seller wallet W6: a Rewards bonus is one ledger line, confirmed to Rewards with that line's id."""

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app_base.core.platform_models import Base
from app_base.integrations.diddirewards import DiddiRewardsAdapter
from app_base.modules.orders.domain.entities import FulfillmentStatus, Order, PaymentStatus
from app_base.modules.rewards.application.facts import RewardFactReporter, RewardFactSender
from app_base.modules.rewards.application.ports import RewardsServiceError
from app_base.modules.rewards.infra.facts_store import InMemoryRewardFactStore
from app_base.modules.shops.application.use_cases import ShopService
from app_base.modules.shops.domain.entities import ShopStatus
from app_base.modules.shops.infra.repositories import InMemoryShopRepository
from app_base.modules.wallet.application.rewards_bonus import RewardsBonusService, bonus_key
from app_base.modules.wallet.domain.entities import WalletEntryType
from app_base.modules.wallet.infra.repositories import InMemoryWalletRepository, SqlWalletRepository


class Rewards:
    """Fake DiddiRewards: remembers the confirmations, can fail them, lists pending actions."""

    def __init__(self):
        self.confirmed = []
        self.pending = []
        self.fail_confirmation = None

    async def pending_actions(self):
        return list(self.pending)

    async def confirm_action(self, action_id, *, status, reference, reason, idempotency_key):
        if self.fail_confirmation is not None:
            raise self.fail_confirmation
        self.confirmed.append({"action_id": action_id, "status": status, "reference": reference,
                               "reason": reason, "key": idempotency_key})
        return {"action_id": action_id, "state": "done" if status == "done" else "pending"}


def _action(action_id="a1", professional="seller-1", amount=1_000, **extra):
    return {"type": "credit_professional", "action_id": action_id, "professional_id": professional,
            "amount_minor": amount, "currency": "XOF", "offer_id": "offer-1", "offer_name": "Welcome bonus", **extra}


async def _world():
    shops = InMemoryShopRepository()
    shop = await ShopService(shops).create("seller-1", "Shop", "Pickup", 3.8, 11.5)
    repository = InMemoryWalletRepository()
    rewards = Rewards()
    return shop, shops, repository, rewards, RewardsBonusService(repository, shops, rewards)


@pytest.mark.asyncio
async def test_an_action_is_credited_once_and_confirmed_with_the_ledger_line_id():
    shop, shops, repository, rewards, service = await _world()
    assert await service.handle_actions([_action()]) == 1
    wallet = await repository.get_by_shop(shop.id)
    assert (wallet.pending_balance, wallet.available_balance) == (0, 1_000)
    (entry,) = repository.entries
    assert entry.entry_type == WalletEntryType.REWARDS_BONUS and entry.idempotency_key == bonus_key("a1")
    assert entry.available_delta == 1_000 and entry.metadata["label"] == "Bonus DIDDI : Welcome bonus"
    assert entry.metadata["offer_id"] == "offer-1"
    assert rewards.confirmed == [{"action_id": "a1", "status": "done", "reference": entry.id, "reason": None,
                                  "key": "diddishop:action-done:a1"}]


@pytest.mark.asyncio
async def test_the_same_action_twice_credits_once_and_confirms_with_the_same_line():
    shop, _shops, repository, rewards, service = await _world()
    await service.handle_actions([_action()])
    await service.handle_actions([_action()])
    assert len(repository.entries) == 1 and (await repository.get_by_shop(shop.id)).available_balance == 1_000
    assert [c["reference"] for c in rewards.confirmed] == [repository.entries[0].id] * 2


@pytest.mark.asyncio
async def test_a_failed_confirmation_keeps_the_credit_and_the_next_round_confirms_it():
    shop, _shops, repository, rewards, service = await _world()
    rewards.fail_confirmation = RewardsServiceError(503)
    assert await service.handle_actions([_action()]) == 0
    assert (await repository.get_by_shop(shop.id)).available_balance == 1_000 and rewards.confirmed == []
    rewards.fail_confirmation = None
    assert await service.handle_actions([_action()]) == 1
    assert len(repository.entries) == 1 and rewards.confirmed[0]["reference"] == repository.entries[0].id


@pytest.mark.asyncio
async def test_a_professional_without_a_shop_gets_a_failed_confirmation_and_no_money():
    _shop, _shops, repository, rewards, service = await _world()
    assert await service.handle_actions([_action(professional="someone-else")]) == 0
    assert repository.entries == []
    assert rewards.confirmed[0]["status"] == "failed" and rewards.confirmed[0]["reason"] == "no_shop_for_professional"


@pytest.mark.asyncio
@pytest.mark.parametrize("override", [{"amount_minor": 0}, {"amount_minor": -5}, {"currency": "EUR"}, {"amount_minor": 12.5}])
async def test_an_invalid_amount_or_currency_is_refused_not_credited(override):
    _shop, _shops, repository, rewards, service = await _world()
    await service.handle_actions([_action(**override)])
    assert repository.entries == [] and rewards.confirmed[0]["status"] == "failed"
    assert rewards.confirmed[0]["reason"] == "invalid_amount_or_currency"


@pytest.mark.asyncio
async def test_an_action_of_another_kind_is_left_alone():
    _shop, _shops, repository, rewards, service = await _world()
    assert await service.handle_actions([{"type": "something_new", "action_id": "x"}]) == 0
    assert repository.entries == [] and rewards.confirmed == []


@pytest.mark.asyncio
async def test_with_several_shops_the_one_that_earned_last_gets_the_bonus():
    shop, shops, repository, rewards, service = await _world()
    other = await ShopService(shops).create("seller-1", "Second", "Pickup", 3.8, 11.5)
    await repository.apply_entry(other.id, "seller-1", WalletEntryType.ORDER_AVAILABLE, 500,
                                 idempotency_key="earned-other", available_delta=500)
    await service.handle_actions([_action()])
    assert (await repository.get_by_shop(other.id)).available_balance == 1_500
    assert await repository.get_by_shop(shop.id) is None


@pytest.mark.asyncio
async def test_with_several_shops_and_no_earnings_the_first_active_one_is_used():
    shop, shops, repository, rewards, service = await _world()
    other = await ShopService(shops).create("seller-1", "Second", "Pickup", 3.8, 11.5)
    first = await shops.get(shop.id)
    first.status = ShopStatus.SUSPENDED
    await shops.save(first)
    await service.handle_actions([_action()])
    assert (await repository.get_by_shop(other.id)).available_balance == 1_000


@pytest.mark.asyncio
async def test_a_bonus_cancels_part_of_a_debt():
    shop, _shops, repository, _rewards, service = await _world()
    await repository.apply_entry(shop.id, "seller-1", WalletEntryType.ORDER_REVERSED, 3_000,
                                 idempotency_key="rev", available_delta=-3_000)
    await service.handle_actions([_action(amount=1_000)])
    assert (await repository.get_by_shop(shop.id)).available_balance == -2_000


@pytest.mark.asyncio
async def test_the_polling_round_credits_what_rewards_still_lists():
    shop, _shops, repository, rewards, service = await _world()
    rewards.pending = [_action("p1", amount=700), _action("p2", amount=300)]
    assert await service.process_pending() == 2
    assert (await repository.get_by_shop(shop.id)).available_balance == 1_000
    assert [c["action_id"] for c in rewards.confirmed] == ["p1", "p2"]


@pytest.mark.asyncio
async def test_one_bad_action_does_not_stop_the_others():
    shop, _shops, repository, rewards, service = await _world()
    rewards.pending = [{"type": "credit_professional", "action_id": None}, _action("ok")]
    assert await service.process_pending() == 1
    assert (await repository.get_by_shop(shop.id)).available_balance == 1_000


def _order(order_id="o1"):
    return Order(order_id, "shop", "c1", 5_000, fulfillment_status=FulfillmentStatus.DELIVERED,
                 payment_status=PaymentStatus.HELD, metadata={"delivery_request": {"customer_user_id": "buyer"}})


class FactsClient:
    def __init__(self, actions):
        self.actions = actions

    async def report_fact(self, fact, fact_id):
        return {"fact_id": fact_id, "status": "accepted", "actions": self.actions}


async def _queued_fact():
    store = InMemoryRewardFactStore()
    await RewardFactReporter(store).report_cancelled(_order())
    return store


@pytest.mark.asyncio
async def test_actions_in_a_fact_answer_are_handed_to_the_bonus_service():
    shop, _shops, repository, rewards, service = await _world()
    store = await _queued_fact()
    sender = RewardFactSender(store, FactsClient([_action()]), actions_handler=service.handle_actions)
    assert await sender.run_once() == 1
    assert (await repository.get_by_shop(shop.id)).available_balance == 1_000 and len(rewards.confirmed) == 1


@pytest.mark.asyncio
async def test_a_failing_bonus_handler_never_makes_the_fact_come_back():
    store = await _queued_fact()

    async def broken(_actions):
        raise RuntimeError("boom")

    sender = RewardFactSender(store, FactsClient([_action()]), actions_handler=broken)
    assert await sender.run_once() == 1
    assert store.records["diddishop:order.cancelled:o1"].status == "delivered"


@pytest.mark.asyncio
async def test_the_adapter_lists_pending_actions_and_confirms_with_the_expected_bodies():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, request.url.query.decode(), request.headers.get("Idempotency-Key"),
                      request.content.decode()))
        if request.method == "GET":
            return httpx.Response(200, json={"actions": [_action()]})
        return httpx.Response(200, json={"action_id": "a1", "state": "done"})

    adapter = DiddiRewardsAdapter(base_url="https://rewards.example", audience="diddirewards",
                                  transport=httpx.MockTransport(handler))
    assert (await adapter.pending_actions())[0]["action_id"] == "a1"
    await adapter.confirm_action("a1", status="done", reference="line-1", reason=None, idempotency_key="k1")
    await adapter.confirm_action("a1", status="failed", reference=None, reason="no_shop", idempotency_key="k2")
    base = "/internal/v1/rewards/integrations/diddishop"
    assert calls[0][:3] == ("GET", f"{base}/actions", "status=pending")
    assert calls[1][:4] == ("POST", f"{base}/actions/a1/done", "", "k1") and '"reference":"line-1"' in calls[1][4].replace(" ", "")
    assert '"reference"' not in calls[2][4] and '"reason":"no_shop"' in calls[2][4].replace(" ", "")


@pytest.mark.asyncio
async def test_the_adapter_raises_the_status_on_an_error_answer():
    adapter = DiddiRewardsAdapter(base_url="https://rewards.example", audience="diddirewards",
                                  transport=httpx.MockTransport(lambda r: httpx.Response(409, json={})))
    with pytest.raises(RewardsServiceError) as error:
        await adapter.confirm_action("a1", status="done", reference="x", reason=None, idempotency_key="k")
    assert error.value.status_code == 409


@pytest_asyncio.fixture
async def sql_repository():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield SqlWalletRepository(async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


@pytest.mark.asyncio
async def test_sql_credits_once_and_finds_the_line_by_its_key(sql_repository):
    shops = InMemoryShopRepository()
    shop = await ShopService(shops).create("seller-1", "Shop", "Pickup", 3.8, 11.5)
    rewards = Rewards()
    service = RewardsBonusService(sql_repository, shops, rewards)
    await service.handle_actions([_action()])
    await service.handle_actions([_action()])
    line = await sql_repository.get_entry_by_key(bonus_key("a1"))
    assert line is not None and line.entry_type == WalletEntryType.REWARDS_BONUS
    assert (await sql_repository.get_by_shop(shop.id)).available_balance == 1_000
    assert {c["reference"] for c in rewards.confirmed} == {line.id}
    assert await sql_repository.get_entry_by_key("missing") is None
