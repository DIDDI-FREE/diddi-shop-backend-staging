"""Ticket 246: operator and service tokens reach the operator routes, through current_actor."""
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from app_base.core.auth_deps import JwtVerifier, current_actor

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _request(audience="diddishop"):
    verifier = JwtVerifier(jwks_url="x", audience="ignored", issuer="")

    async def keys():
        return {"k": KEY.public_key()}

    verifier._load_keys = keys
    state = SimpleNamespace(settings=SimpleNamespace(environment="staging", jwt_audience=audience),
                            jwt_verifier=verifier)
    return SimpleNamespace(app=SimpleNamespace(state=state))


def _token(key=KEY, **claims):
    return jwt.encode({"exp": 9999999999, **claims}, key, "RS256", headers={"kid": "k"})


async def _actor(token, **kw):
    return await current_actor(_request(**kw), authorization=f"Bearer {token}", x_actor_id=None)


@pytest.mark.asyncio
async def test_operator_token_with_role_claim_is_admin():
    assert (await _actor(_token(sub="op1", role="admin"))).actor_type == "admin"


@pytest.mark.asyncio
async def test_user_token_without_audience_is_a_user():
    assert (await _actor(_token(sub="u1"))).actor_type == "user"


@pytest.mark.asyncio
async def test_service_token_naming_diddishop_is_accepted():
    actor = await _actor(_token(sub="service:diddirewards", role="service", aud="diddishop",
                                scope="diddirewards:referrals:write"))
    assert actor.actor_type == "service"
    assert "diddirewards:referrals:write" in actor.scopes


@pytest.mark.asyncio
async def test_token_for_another_audience_is_rejected():
    with pytest.raises(HTTPException) as error:
        await _actor(_token(sub="service:x", role="service", aud="diddipay"))
    assert error.value.status_code == 401


@pytest.mark.asyncio
async def test_forged_signature_with_admin_role_is_rejected():
    with pytest.raises(HTTPException) as error:
        await _actor(_token(key=OTHER_KEY, sub="evil", role="admin"))
    assert error.value.status_code == 401
