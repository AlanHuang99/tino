'''Validate Cloudflare Access application JWTs and map them to TINO users.'''

import json
import re
from asyncio import Lock
from base64 import urlsafe_b64decode
from collections.abc import Callable
from time import monotonic

import httpx
from joserfc import jwt
from joserfc.errors import InvalidKeyIdError, JoseError
from joserfc.jwk import KeySet
from joserfc.jwt import JWTClaimsRegistry

from ..models import User

_ALGORITHM = 'RS256'
_COLLABORATOR_GROUP = 'collaborators'
_EMAIL_PATTERN = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


class CloudflareAccessError(Exception):
    '''An authentication failure whose safe string is only a category.'''

    def __init__(self, category: str):
        self.category = category
        super().__init__(category)


class CloudflareAccessVerifier:  # pylint: disable=too-many-instance-attributes
    '''Cache Access signing keys and verify application tokens.'''

    def __init__(  # pylint: disable=too-many-arguments
        self,
        team_domain: str,
        audience: str,
        admin_emails: set[str],
        admin_groups: set[str],
        *,
        jwks_ttl_seconds: int = 3600,
        clock: Callable[[], float] = monotonic,
    ):
        self.team_domain = team_domain.rstrip('/')
        self.audience = audience
        self.admin_emails = {email.strip().lower() for email in admin_emails}
        self.admin_groups = set(admin_groups)
        self.jwks_ttl_seconds = jwks_ttl_seconds
        self.clock = clock
        self._client: httpx.AsyncClient | None = None
        self._key_set: KeySet | None = None
        self._loaded_at = 0.0
        self._refresh_lock = Lock()

    async def start(self, client: httpx.AsyncClient) -> None:
        '''Attach the shared HTTP client and fetch initial signing keys.'''
        self._client = client
        await self._refresh_keys()

    async def verify(self, assertion: str | None) -> User:
        '''Verify one Access assertion and return its normalized TINO user.'''
        if not assertion:
            raise CloudflareAccessError('missing_assertion')

        header = self._decode_header(assertion)
        if header.get('alg') != _ALGORITHM:
            raise CloudflareAccessError('unsupported_algorithm')
        kid = header.get('kid')
        if not isinstance(kid, str) or not kid:
            raise CloudflareAccessError('missing_kid')

        await self._ensure_key(kid)
        try:
            token = jwt.decode(
                assertion,
                self._key_set,
                algorithms=[_ALGORITHM],
            )
            registry = JWTClaimsRegistry(
                iss={'essential': True, 'value': self.team_domain},
                aud={'essential': True, 'value': self.audience},
                exp={'essential': True},
                nbf={'essential': False},
                email={'essential': True},
            )
            registry.validate(token.claims)
        except (JoseError, TypeError, ValueError) as exc:
            raise CloudflareAccessError('invalid_token') from exc

        email = token.claims['email']
        if not isinstance(email, str):
            raise CloudflareAccessError('invalid_email')
        email = email.strip().lower()
        if not _EMAIL_PATTERN.fullmatch(email):
            raise CloudflareAccessError('invalid_email')

        groups = [_COLLABORATOR_GROUP]
        if email in self.admin_emails:
            groups.extend(sorted(self.admin_groups - {_COLLABORATOR_GROUP}))
        return User(username=email, email=email, groups=groups)

    @staticmethod
    def _decode_header(assertion: str) -> dict:
        try:
            segment = assertion.split('.', maxsplit=1)[0]
            padding = '=' * (-len(segment) % 4)
            header = json.loads(urlsafe_b64decode(segment + padding))
        except (UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError) as exc:
            raise CloudflareAccessError('malformed_token') from exc
        if not isinstance(header, dict):
            raise CloudflareAccessError('malformed_token')
        return header

    def _has_key(self, kid: str) -> bool:
        if self._key_set is None:
            return False
        try:
            self._key_set.get_by_kid(kid)
        except InvalidKeyIdError:
            return False
        return True

    async def _ensure_key(self, kid: str) -> None:
        refreshed = False
        cache_expired = (
            self._key_set is None
            or self.clock() - self._loaded_at >= self.jwks_ttl_seconds
        )
        if cache_expired:
            try:
                await self._refresh_keys()
                refreshed = True
            except CloudflareAccessError:
                if self._has_key(kid):
                    return
                raise

        if self._has_key(kid):
            return
        if not refreshed:
            await self._refresh_keys()
        if not self._has_key(kid):
            raise CloudflareAccessError('unknown_key')

    async def _refresh_keys(self) -> None:
        if self._client is None:
            raise CloudflareAccessError('verifier_not_started')
        async with self._refresh_lock:
            try:
                response = await self._client.get(
                    f'{self.team_domain}/cdn-cgi/access/certs',
                )
                response.raise_for_status()
                key_set = KeySet.import_key_set(response.json())
                if not key_set.as_dict().get('keys'):
                    raise ValueError('empty key set')
            except (httpx.HTTPError, JoseError, TypeError, ValueError) as exc:
                raise CloudflareAccessError('jwks_unavailable') from exc
            self._key_set = key_set
            self._loaded_at = self.clock()
