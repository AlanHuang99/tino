'''OIDC authentication and role-based access control.'''

from logging import getLogger
from pathlib import Path

from authlib.integrations.starlette_client import OAuth
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, RedirectResponse
from starlette.requests import HTTPConnection

from . import config
from .models import AccessEntry, User
from .services.api_keys import ApiKeyService
from .services.cloudflare_access import CloudflareAccessError, CloudflareAccessVerifier

logger = getLogger(__name__)

_LOGIN_HTML = str(Path(__file__).resolve().parent / 'static' / 'login.html')

router = APIRouter(tags=['auth'])

oauth = OAuth()

ROLE_HIERARCHY = {'viewer': 0, 'editor': 1, 'committer': 2}

_api_key_service = ApiKeyService(config.TINO_DATA_DIR / 'api_keys.yml')


def get_api_key_service() -> ApiKeyService:
    '''Return the global :class:`~tino.services.api_keys.ApiKeyService` instance.'''
    return _api_key_service


# ── Authentication ──


async def setup_oauth():
    '''Register the OIDC provider with authlib and pre-fetch discovery metadata.'''
    logger.info('Registering OIDC provider: %s', config.TINO_OIDC_DISCOVERY_URL)
    oauth.register(
        name='oidc',
        client_id=config.TINO_OIDC_CLIENT_ID,
        client_secret=config.TINO_OIDC_CLIENT_SECRET,
        server_metadata_url=config.TINO_OIDC_DISCOVERY_URL,
        client_kwargs={'scope': 'openid email profile'},
    )
    await oauth.oidc.load_server_metadata()
    logger.info('OIDC provider ready (client_id=%s)', config.TINO_OIDC_CLIENT_ID)


_NOAUTH_USER = User(
    username='tino',
    email='tino@localhost',
    groups=list(config.TINO_ADMIN_GROUPS),
)


async def authenticate_cloudflare_connection(connection: HTTPConnection) -> User:
    '''Verify the Access assertion attached to an HTTP or WebSocket connection.'''
    verifier: CloudflareAccessVerifier | None = getattr(
        connection.app.state,
        'cloudflare_access_verifier',
        None,
    )
    if verifier is None:
        raise CloudflareAccessError('verifier_unavailable')
    assertion = connection.headers.get('Cf-Access-Jwt-Assertion')
    return await verifier.verify(assertion)


async def get_websocket_user(websocket: WebSocket) -> User | None:
    '''Resolve the same identity model for collaboration WebSockets.'''
    if config.TINO_AUTH_DISABLED:
        return _NOAUTH_USER
    if config.TINO_CLOUDFLARE_ACCESS_ENABLED:
        try:
            return await authenticate_cloudflare_connection(websocket)
        except CloudflareAccessError as exc:
            logger.warning(
                'Cloudflare Access WebSocket authentication failed for %s: %s',
                websocket.url.path,
                exc.category,
            )
            return None
    user_data = websocket.session.get('user')
    return User(**user_data) if user_data else None


async def get_current_user(request: Request) -> User:
    '''Extract the authenticated user from the session or an API key Bearer token.'''
    if config.TINO_AUTH_DISABLED:
        logger.debug('Auth disabled, returning noauth user')
        return _NOAUTH_USER

    if config.TINO_CLOUDFLARE_ACCESS_ENABLED:
        cached_user = getattr(request.state, 'user', None)
        if cached_user is not None:
            return cached_user
        try:
            return await authenticate_cloudflare_connection(request)
        except CloudflareAccessError as exc:
            logger.warning(
                'Cloudflare Access authentication failed for %s: %s',
                request.url.path,
                exc.category,
            )
            raise HTTPException(401, 'Not authenticated') from None

    auth_header = request.headers.get('Authorization', '')
    if auth_header.startswith('Bearer '):
        token = auth_header[7:]
        key = _api_key_service.verify(token)
        if key is None:
            logger.warning('Invalid API key from %s', request.url.path)
            raise HTTPException(401, 'Invalid API key')
        logger.debug('API key auth: %s (%s)', key['id'], key.get('label', ''))
        return User(
            username=f'apikey:{key["id"]}',
            email='',
            groups=[],
            api_key_access=key.get('access', {}),
        )

    user_data = request.session.get('user')
    if not user_data:
        logger.debug('No session user for %s', request.url.path)
        raise HTTPException(401, 'Not authenticated')
    return User(**user_data)


# ── Authorization ──


def is_global_admin(user: User) -> bool:
    '''Check if the user belongs to any of the configured admin groups.'''
    return bool(config.TINO_ADMIN_GROUPS & set(user.groups))


def resolve_role(user: User, access: list[AccessEntry], slug: str | None = None) -> str | None:
    '''Return the highest role the user holds in a bucket, or ``None`` if no access.

    For API key users the role is looked up directly from ``user.api_key_access``
    using *slug*; the bucket ACL is ignored.
    '''
    if user.api_key_access is not None:
        return user.api_key_access.get(slug) if slug else None

    if is_global_admin(user):
        return 'committer'

    if not access:
        default = config.TINO_DEFAULT_ROLE
        return default if default != 'none' else None

    best = None
    for entry in access:
        if entry.group in user.groups:
            if best is None or ROLE_HIERARCHY.get(entry.role, 0) > ROLE_HIERARCHY.get(best, 0):
                best = entry.role
    return best


def check_access(user: User, access: list[AccessEntry], min_role: str,
                 slug: str | None = None) -> None:
    '''Raise 403 if the user lacks the minimum required role on a bucket.'''
    if is_global_admin(user):
        return

    role = resolve_role(user, access, slug)
    if role is None:
        raise HTTPException(403, 'You do not have access to this bucket')

    if ROLE_HIERARCHY.get(role, 0) < ROLE_HIERARCHY.get(min_role, 0):
        raise HTTPException(403, f'{min_role} role required')


# ── Routes ──


@router.get('/login', include_in_schema=False)
async def login_page():
    '''Serve the login page or restart Cloudflare Access authentication.'''
    if config.TINO_CLOUDFLARE_ACCESS_ENABLED:
        return RedirectResponse('/cdn-cgi/access/logout')
    return FileResponse(_LOGIN_HTML)


@router.get('/oidc/login', include_in_schema=False)
async def login(request: Request):
    '''Redirect the user to the OIDC provider for authentication.'''
    redirect_uri = f'{config.TINO_BASE_URL}/oidc/callback'
    return await oauth.oidc.authorize_redirect(request, redirect_uri)


@router.get('/oidc/callback', include_in_schema=False)
async def callback(request: Request):
    '''Handle the OIDC callback, exchange code for tokens, and create a session.'''
    token    = await oauth.oidc.authorize_access_token(request)
    userinfo = token.get('userinfo', {})

    if not userinfo:
        raise HTTPException(400, 'No user info in token response')

    groups_claim = config.TINO_OIDC_GROUPS_CLAIM

    request.session['user'] = {
        'username': userinfo.get('preferred_username', userinfo.get('sub', '')),
        'email': userinfo.get('email', ''),
        'groups': userinfo.get(groups_claim, []),
    }

    if token.get('id_token'):
        request.session['id_token'] = token['id_token']

    logger.info('Authenticated via OIDC (user: %s)', request.session['user']['username'])
    return RedirectResponse(url='/')


@router.get('/logout', include_in_schema=False)
async def logout(request: Request):
    '''Clear the session and redirect to the OIDC provider's logout endpoint.'''
    id_token = request.session.get('id_token')
    request.session.clear()
    if config.TINO_CLOUDFLARE_ACCESS_ENABLED:
        return RedirectResponse('/cdn-cgi/access/logout')
    login_url = f'{config.TINO_BASE_URL}/login'

    end_session_url = None
    try:
        metadata = await oauth.oidc.load_server_metadata()
        end_session_url = metadata.get('end_session_endpoint')
    except (OSError, KeyError, ValueError):
        logger.warning('Could not load OIDC metadata for logout')

    if end_session_url:
        params = f'post_logout_redirect_uri={login_url}'
        if id_token:
            params += f'&id_token_hint={id_token}'
        return RedirectResponse(url=f'{end_session_url}?{params}')

    return RedirectResponse(url='/login')


@router.get('/api/me')
async def me(user: User = Depends(get_current_user)):
    '''Return the currently authenticated user's info including admin status.'''
    data = user.model_dump()
    data['is_admin'] = is_global_admin(user)
    return data
