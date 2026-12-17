'''OIDC authentication and role-based access control.'''

from logging import getLogger
from pathlib import Path

from authlib.integrations.starlette_client import OAuth
from fastapi import APIRouter, Depends, Form, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse

from . import config
from .models import AccessEntry, User
from .services.api_keys import ApiKeyService
from .services.local_auth import LocalUserService

logger = getLogger(__name__)

_LOGIN_HTML = str(Path(__file__).resolve().parent / 'static' / 'login.html')

router = APIRouter(tags=['auth'])

oauth = OAuth()

ROLE_HIERARCHY = {'viewer': 0, 'editor': 1, 'committer': 2}

_api_key_service = ApiKeyService(config.TINO_DATA_DIR / 'api_keys.yml')


def get_api_key_service() -> ApiKeyService:
    '''Return the global :class:`~tino.services.api_keys.ApiKeyService` instance.'''
    return _api_key_service


def get_local_user_service() -> LocalUserService:
    '''Return the configured local username/password service.'''
    return LocalUserService(config.TINO_LOCAL_USERS_FILE)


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


def get_current_user(request: Request) -> User:
    '''Extract the authenticated user from the session or an API key Bearer token.'''
    if config.TINO_AUTH_DISABLED:
        logger.debug('Auth disabled, returning noauth user')
        return _NOAUTH_USER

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


def get_websocket_user(websocket: WebSocket) -> User | None:
    '''Extract the authenticated user for a WebSocket connection.'''
    if config.TINO_AUTH_DISABLED:
        logger.debug('Auth disabled, returning noauth user for websocket')
        return _NOAUTH_USER

    user_data = websocket.session.get('user')
    return User(**user_data) if user_data else None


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
    '''Serve the login page.'''
    return FileResponse(_LOGIN_HTML)


@router.post('/login', include_in_schema=False)
async def local_login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
):
    '''Authenticate a local username/password login and create a session.'''
    if not config.TINO_LOCAL_AUTH_ENABLED:
        raise HTTPException(404, 'Local login is not enabled')

    user = get_local_user_service().authenticate(username, password)
    if not user:
        return PlainTextResponse('Invalid username or password', status_code=401)

    request.session['user'] = user.model_dump()
    logger.info('Authenticated via local login (user: %s)', user.username)
    return RedirectResponse(url='/', status_code=303)


@router.get('/oidc/login', include_in_schema=False)
async def login(request: Request):
    '''Redirect the user to the OIDC provider for authentication.'''
    if not config.TINO_OIDC_DISCOVERY_URL:
        raise HTTPException(404, 'OIDC login is not configured')

    redirect_uri = f'{config.TINO_BASE_URL}/oidc/callback'
    return await oauth.oidc.authorize_redirect(request, redirect_uri)


@router.get('/oidc/callback', include_in_schema=False)
async def callback(request: Request):
    '''Handle the OIDC callback, exchange code for tokens, and create a session.'''
    if not config.TINO_OIDC_DISCOVERY_URL:
        raise HTTPException(404, 'OIDC login is not configured')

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
