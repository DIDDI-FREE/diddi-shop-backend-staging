
from app_base.core.errors import (
    AlreadyOwnedError,
    ConflictError,
    DigitalDisabledError,
    InsufficientStockError,
    NotFoundError,
)
from app_base.modules.cart.domain.entities import Cart, CartLine, CartRepository
from app_base.modules.catalog.domain.entities import ProductKind, ProductRepository
from app_base.modules.library.domain.entities import EntitlementRepository


class CartService:
    def __init__(
        self, repository: CartRepository, products: ProductRepository, library: EntitlementRepository | None = None,
        *, digital_enabled: bool = True,
    ):
        self.repository = repository
        self.products = products
        self.library = library
        self.digital_enabled = digital_enabled

    async def get(self, customer_id: str) -> Cart:
        return await self.repository.get_or_create(customer_id)

    async def details(self, customer_id: str) -> tuple[Cart, list[dict], list[dict]]:
        cart = await self.get(customer_id)
        lines: list[dict] = []
        shop_totals: dict[str, int] = {}
        for line in cart.lines:
            product = await self.products.get(line.product_id)
            if product is None:
                continue
            line_total = product.price_minor * line.quantity
            lines.append({
                "product_id": line.product_id,
                "shop_id": line.shop_id,
                "quantity": line.quantity,
                "title": product.title,
                "kind": product.kind.value,
                "page_count": product.document_pages,
                "unit_price_minor": product.price_minor,
                "line_total_minor": line_total,
            })
            shop_totals[line.shop_id] = shop_totals.get(line.shop_id, 0) + line_total
        shops = [
            {"shop_id": shop_id, "subtotal_minor": subtotal_minor}
            for shop_id, subtotal_minor in sorted(shop_totals.items())
        ]
        return cart, lines, shops

    async def merge(self, customer_id: str, wanted_lines: list[tuple[str, int]]) -> tuple[Cart, list[dict]]:
        """Fold a visitor's cart (kept on the device) into the account's cart when they log in.

        The quantity kept is the larger of the two, so playing the same merge twice changes nothing. A line that
        cannot be kept is reported, never an error: the rest of the cart is merged anyway."""
        cart = await self.get(customer_id)
        wanted: dict[str, int] = {}
        for product_id, quantity in wanted_lines:
            wanted[product_id] = max(wanted.get(product_id, 0), quantity)
        issues: list[dict] = []
        for product_id, quantity in wanted.items():
            product = await self.products.get(product_id)
            if product is None:
                issues.append({"product_id": product_id, "reason": "not_found"})
                continue
            if product.status.value != "published" or (
                product.kind == ProductKind.DIGITAL and not self.digital_enabled
            ):
                issues.append({"product_id": product_id, "reason": "unavailable"})
                continue
            existing = next((line for line in cart.lines if line.product_id == product_id), None)
            if product.kind == ProductKind.DIGITAL:
                if self.library is not None and await self.library.owns(customer_id, product_id):
                    issues.append({"product_id": product_id, "reason": "already_owned"})
                elif existing is None:
                    cart.lines.append(CartLine(product.id, product.shop_id, 1))
                continue
            if product.stock <= 0:
                issues.append({"product_id": product_id, "reason": "out_of_stock", "available_quantity": 0})
                continue
            target = max(existing.quantity if existing else 0, quantity)
            if target > product.stock:
                target = product.stock
                issues.append({
                    "product_id": product_id, "reason": "quantity_reduced", "available_quantity": product.stock,
                })
            if existing is not None:
                existing.quantity = target
            else:
                cart.lines.append(CartLine(product.id, product.shop_id, target))
        await self.repository.save(cart)
        return cart, issues

    async def add(self, customer_id: str, product_id: str, quantity: int) -> Cart:
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        product = await self.products.get(product_id)
        if product is None:
            raise NotFoundError("product not found")
        if product.status.value != "published":
            raise ConflictError("product is not purchasable")
        cart = await self.get(customer_id)
        if product.kind == ProductKind.DIGITAL:
            # Bought once, whatever the number asked: nothing to count, nothing to run out of.
            if not self.digital_enabled:
                raise DigitalDisabledError("digital products are not available")
            if self.library is not None and await self.library.owns(customer_id, product_id):
                raise AlreadyOwnedError("you already own this product")
            if not any(line.product_id == product_id for line in cart.lines):
                cart.lines.append(CartLine(product.id, product.shop_id, 1))
                await self.repository.save(cart)
            return cart
        for line in cart.lines:
            if line.product_id == product_id:
                if product.stock < line.quantity + quantity:
                    raise InsufficientStockError(
                        "Stock insuffisant",
                        details={
                            "product_id": product_id,
                            "requested_quantity": line.quantity + quantity,
                            "available_quantity": product.stock,
                        },
                    )
                line.quantity += quantity
                await self.repository.save(cart)
                return cart
        if product.stock < quantity:
            raise InsufficientStockError(
                "Stock insuffisant",
                details={
                    "product_id": product_id,
                    "requested_quantity": quantity,
                    "available_quantity": product.stock,
                },
            )
        cart.lines.append(CartLine(product.id, product.shop_id, quantity))
        await self.repository.save(cart)
        return cart

    async def set_quantity(self, customer_id: str, product_id: str, quantity: int) -> Cart:
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        cart = await self.get(customer_id)
        line = next((line for line in cart.lines if line.product_id == product_id), None)
        if line is None:
            raise NotFoundError("cart line not found")
        product = await self.products.get(product_id)
        if product is None or product.status.value != "published":
            raise ConflictError("product is not purchasable")
        if product.kind == ProductKind.DIGITAL:
            if quantity != 1:
                raise ConflictError("a digital product is bought once")
            return cart
        if product.stock < quantity:
            raise InsufficientStockError(
                "Stock insuffisant",
                details={
                    "product_id": product_id,
                    "requested_quantity": quantity,
                    "available_quantity": product.stock,
                },
            )
        line.quantity = quantity
        await self.repository.save(cart)
        return cart

    async def remove(self, customer_id: str, product_id: str) -> Cart:
        cart = await self.get(customer_id)
        original_size = len(cart.lines)
        cart.lines = [line for line in cart.lines if line.product_id != product_id]
        if len(cart.lines) == original_size:
            raise NotFoundError("cart line not found")
        await self.repository.save(cart)
        return cart
