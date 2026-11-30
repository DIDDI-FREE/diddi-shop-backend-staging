from app_base.main import app


def test_openapi_declares_frontend_response_schemas():
    paths = app.openapi()["paths"]

    expected = {
        ("GET", "/v1/shops/{shop_id}"): "ShopResponse",
        ("GET", "/v1/shops/mine"): "ShopListResponse",
        ("PATCH", "/v1/shops/{shop_id}"): "ShopResponse",
        ("GET", "/v1/catalog/categories"): "CategoryListResponse",
        ("GET", "/v1/catalog/products"): "ProductListResponse",
        ("GET", "/v1/catalog/products/{product_id}"): "ProductResponse",
        ("GET", "/v1/catalog/products/{product_id}/photos"): "ProductPhotoListResponse",
        ("POST", "/v1/catalog/products/{product_id}/photos/upload-session"): "UploadSessionResponse",
        ("GET", "/v1/cart"): "CartResponse",
        ("PATCH", "/v1/cart/lines/{product_id}"): "CartResponse",
        ("GET", "/v1/orders"): "OrderListResponse",
        ("GET", "/v1/orders/{order_id}"): "OrderResponse",
        ("POST", "/v1/checkouts"): "CheckoutResponse",
        ("GET", "/v1/claims/orders/{order_id}"): "ClaimResponse",
        ("POST", "/v1/claims/orders/{order_id}/evidence/upload-session"): "UploadSessionResponse",
    }

    for (method, path), schema in expected.items():
        operation = paths[path][method.lower()]
        response_schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
        assert response_schema["$ref"] == f"#/components/schemas/{schema}"

    for path in ("/v1/checkouts", "/v1/checkouts/{checkout_id}/retry"):
        headers = paths[path]["post"]["responses"]["200"]["headers"]
        assert headers["Idempotency-Replayed"]["schema"]["enum"] == ["true", "false"]
    assert "PAYMENT_PHONE_REQUIRED" in paths["/v1/checkouts/{checkout_id}/retry"]["post"]["responses"]["422"]["description"]


def test_openapi_enumerates_product_statuses_and_xof():
    schemas = app.openapi()["components"]["schemas"]
    product = schemas["ProductResponse"]["properties"]
    assert product["currency"]["const"] == "XOF"
    assert product["status"]["enum"] == ["draft", "published", "paused", "retired"]


def test_openapi_describes_browser_return_retry_body_and_payment_action():
    schema = app.openapi()
    paths = schema["paths"]
    assert "text/html" in paths["/payments/return"]["get"]["responses"]["200"]["content"]
    body = paths["/v1/checkouts/{checkout_id}/retry"]["post"]["requestBody"]
    assert not body.get("required", False)
    models = schema["components"]["schemas"]
    assert {"return_url", "return_target"} <= models["RetryCheckoutPaymentRequest"]["properties"].keys()
    assert "next_action" in models["CheckoutPaymentResponse"]["properties"]
    assert "redirect" in models["CheckoutPaymentNextAction"]["properties"]["type"]["enum"]
