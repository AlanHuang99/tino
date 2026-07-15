from datetime import UTC, datetime, timedelta

import httpx
import pytest
from joserfc import jwt
from joserfc.jwk import OctKey, RSAKey

from tino.services.cloudflare_access import (
    CloudflareAccessError,
    CloudflareAccessVerifier,
)

TEAM_DOMAIN = 'https://example-team.cloudflareaccess.com'
AUDIENCE = 'access-audience'


@pytest.fixture
def anyio_backend():
    return 'asyncio'


def make_key(kid='key-1'):
    return RSAKey.generate_key(
        parameters={'kid': kid, 'use': 'sig', 'alg': 'RS256'},
    )


def make_claims(**overrides):
    now = datetime.now(UTC)
    claims = {
        'iss': TEAM_DOMAIN,
        'aud': [AUDIENCE],
        'email': '  Collaborator@Example.COM ',
        'exp': now + timedelta(minutes=5),
        'nbf': now - timedelta(seconds=5),
    }
    claims.update(overrides)
    return claims


def sign(key, claims=None, alg='RS256'):
    return jwt.encode(
        {'alg': alg, 'kid': key.kid},
        claims or make_claims(),
        key,
        algorithms=[alg],
    )


def verifier(clock=lambda: 100.0):
    return CloudflareAccessVerifier(
        TEAM_DOMAIN,
        AUDIENCE,
        {'owner@example.com'},
        {'admins'},
        clock=clock,
    )


def jwks_transport(key, requests=None):
    def handler(request):
        if requests is not None:
            requests.append(request)
        return httpx.Response(
            200,
            json={'keys': [key.as_dict()]},
            request=request,
        )
    return httpx.MockTransport(handler)


@pytest.mark.anyio
async def test_valid_token_maps_normalized_collaborator_and_admin():
    key = make_key()
    async with httpx.AsyncClient(transport=jwks_transport(key)) as client:
        service = verifier()
        await service.start(client)
        collaborator = await service.verify(sign(key))
        owner = await service.verify(
            sign(key, make_claims(email='OWNER@EXAMPLE.COM')),
        )

    assert collaborator.username == 'collaborator@example.com'
    assert collaborator.email == 'collaborator@example.com'
    assert collaborator.groups == ['collaborators']
    assert owner.groups == ['collaborators', 'admins']


@pytest.mark.anyio
@pytest.mark.parametrize(
    ('claims', 'category'),
    [
        (make_claims(iss='https://wrong.cloudflareaccess.com'), 'invalid_token'),
        (make_claims(aud=['wrong-audience']), 'invalid_token'),
        (make_claims(exp=datetime.now(UTC) - timedelta(seconds=1)), 'invalid_token'),
        (make_claims(nbf=datetime.now(UTC) + timedelta(minutes=1)), 'invalid_token'),
        ({key: value for key, value in make_claims().items() if key != 'email'}, 'invalid_token'),
        (make_claims(email='not-an-email'), 'invalid_email'),
    ],
)
async def test_claim_failures_are_rejected(claims, category):
    key = make_key()
    async with httpx.AsyncClient(transport=jwks_transport(key)) as client:
        service = verifier()
        await service.start(client)
        with pytest.raises(CloudflareAccessError) as caught:
            await service.verify(sign(key, claims))

    assert caught.value.category == category
    assert str(caught.value) == category


@pytest.mark.anyio
async def test_missing_bad_signature_and_unsupported_algorithm_fail_closed():
    trusted = make_key()
    attacker = RSAKey.generate_key(
        parameters={'kid': trusted.kid, 'use': 'sig', 'alg': 'RS256'},
    )
    async with httpx.AsyncClient(transport=jwks_transport(trusted)) as client:
        service = verifier()
        await service.start(client)
        with pytest.raises(CloudflareAccessError, match='missing_assertion'):
            await service.verify(None)
        with pytest.raises(CloudflareAccessError, match='invalid_token'):
            await service.verify(sign(attacker))

        oct_key = OctKey.import_key(
            b'01234567890123456789012345678901',
            parameters={'kid': 'oct-key'},
        )
        hs_token = jwt.encode(
            {'alg': 'HS256', 'kid': 'oct-key'},
            make_claims(),
            oct_key,
            algorithms=['HS256'],
        )
        with pytest.raises(CloudflareAccessError, match='unsupported_algorithm'):
            await service.verify(hs_token)


@pytest.mark.anyio
async def test_unknown_kid_refreshes_once_and_uses_rotated_key():
    old_key = make_key('old-key')
    new_key = make_key('new-key')
    requests = []

    def handler(request):
        requests.append(request)
        key = old_key if len(requests) == 1 else new_key
        return httpx.Response(200, json={'keys': [key.as_dict()]}, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = verifier()
        await service.start(client)
        user = await service.verify(sign(new_key))

    assert user.email == 'collaborator@example.com'
    assert len(requests) == 2


@pytest.mark.anyio
async def test_expired_cache_uses_known_key_when_refresh_is_unavailable():
    key = make_key()
    now = [100.0]
    requests = []

    def handler(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(200, json={'keys': [key.as_dict()]}, request=request)
        return httpx.Response(503, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = CloudflareAccessVerifier(
            TEAM_DOMAIN,
            AUDIENCE,
            set(),
            {'admins'},
            jwks_ttl_seconds=3600,
            clock=lambda: now[0],
        )
        await service.start(client)
        now[0] = 3801.0
        user = await service.verify(sign(key))

    assert user.email == 'collaborator@example.com'
    assert len(requests) == 2
