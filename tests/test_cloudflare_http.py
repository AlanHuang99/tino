import importlib
import logging

import git
import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from tino import config
from tino.app import create_app
from tino.auth import get_current_user
from tino.dependencies import (
    get_bucket_service,
    get_collab_manager,
    get_compiler_service,
    get_file_service,
    get_font_service,
    get_git_service,
    get_review_service,
    get_search_service,
    get_template_service,
)
from tino.models import User
from tino.services.cloudflare_access import CloudflareAccessError

HEADER = {'Cf-Access-Jwt-Assertion': 'valid-assertion'}


@pytest.fixture
def anyio_backend():
    return 'asyncio'


class StubVerifier:
    def __init__(self):
        self.assertions = []

    async def start(self, client):
        assert client is not None

    async def verify(self, assertion):
        self.assertions.append(assertion)
        if assertion != 'valid-assertion':
            raise CloudflareAccessError('invalid_token')
        return User(
            username='owner@example.com',
            email='owner@example.com',
            groups=['collaborators', 'admins'],
        )


@pytest.fixture
def access_app(tmp_path, monkeypatch):
    data_dir = tmp_path / 'data'
    bucket_dir = data_dir / 'buckets'
    package_dir = data_dir / 'packages'
    font_dir = data_dir / 'fonts'
    for path in (data_dir, bucket_dir, package_dir, font_dir):
        path.mkdir(parents=True)

    values = {
        'TINO_AUTH_DISABLED': False,
        'TINO_CLOUDFLARE_ACCESS_ENABLED': True,
        'TINO_CLOUDFLARE_TEAM_DOMAIN': 'https://example-team.cloudflareaccess.com',
        'TINO_CLOUDFLARE_ACCESS_AUD': 'access-audience',
        'TINO_ADMIN_EMAILS': {'owner@example.com'},
        'TINO_ADMIN_GROUPS': {'admins'},
        'TINO_OIDC_DISCOVERY_URL': None,
        'TINO_OIDC_CLIENT_SECRET': None,
        'TINO_MCP_ENABLED': False,
        'TINO_BASE_URL': 'https://tino.example.org',
        'TINO_DEFAULT_ROLE': 'committer',
        'TINO_DATA_DIR': data_dir,
        'TINO_BUCKET_DIR': bucket_dir,
        'TINO_PACKAGE_DIR': package_dir,
        'TINO_FONT_DIR': font_dir,
    }
    for name, value in values.items():
        monkeypatch.setattr(config, name, value)

    factories = (
        get_bucket_service,
        get_collab_manager,
        get_compiler_service,
        get_file_service,
        get_font_service,
        get_git_service,
        get_review_service,
        get_search_service,
        get_template_service,
    )
    for factory in factories:
        factory.cache_clear()

    stub = StubVerifier()
    app_module = importlib.import_module('tino.app')
    monkeypatch.setattr(
        app_module,
        'CloudflareAccessVerifier',
        lambda *args, **kwargs: stub,
    )

    yield create_app(), stub, bucket_dir

    for factory in factories:
        factory.cache_clear()


def test_me_uses_verified_access_identity(access_app):
    app, stub, _ = access_app
    with TestClient(app) as client:
        response = client.get('/api/me', headers=HEADER)

    assert response.status_code == 200
    assert response.json() == {
        'username': 'owner@example.com',
        'email': 'owner@example.com',
        'groups': ['collaborators', 'admins'],
        'api_key_access': None,
        'is_admin': True,
    }
    assert stub.assertions == ['valid-assertion']


def test_invalid_assertion_is_401_without_token_logging(access_app, caplog):
    app, _, _ = access_app
    with caplog.at_level(logging.WARNING), TestClient(app) as client:
        response = client.get(
            '/api/me',
            headers={'Cf-Access-Jwt-Assertion': 'secret-invalid-token'},
        )

    assert response.status_code == 401
    assert response.json() == {'detail': 'Not authenticated'}
    assert 'invalid_token' in caplog.text
    assert 'secret-invalid-token' not in caplog.text


def test_access_login_and_logout_clear_at_cloudflare(access_app):
    app, _, _ = access_app
    with TestClient(app) as client:
        login = client.get('/login', follow_redirects=False)
        logout = client.get('/logout', follow_redirects=False)

    assert login.status_code == 307
    assert login.headers['location'] == '/cdn-cgi/access/logout'
    assert logout.status_code == 307
    assert logout.headers['location'] == '/cdn-cgi/access/logout'


def test_review_commit_is_attributed_to_verified_email(access_app):
    app, _, bucket_dir = access_app
    with TestClient(app) as client:
        created = client.post(
            '/api/buckets',
            json={'slug': 'paper', 'name': 'Paper'},
            headers=HEADER,
        )
        assert created.status_code == 201
        file_response = client.post(
            '/api/buckets/paper/files',
            json={'path': 'main.typ', 'content': 'Hello'},
            headers=HEADER,
        )
        assert file_response.status_code == 201
        comment = client.post(
            '/api/buckets/paper/comments',
            json={
                'path': 'main.typ',
                'body': 'Please clarify.',
                'anchor': {
                    'line': 1,
                    'column': 1,
                    'end_line': 1,
                    'end_column': 6,
                    'from_offset': 0,
                    'to_offset': 5,
                    'quote': 'Hello',
                },
            },
            headers=HEADER,
        )

    assert comment.status_code == 201
    assert comment.json()['created_by'] == 'owner@example.com'
    repo = git.Repo(bucket_dir / 'paper')
    assert repo.head.commit.author.email == 'owner@example.com'


@pytest.mark.anyio
async def test_access_disabled_keeps_oidc_session_identity(monkeypatch):
    monkeypatch.setattr(config, 'TINO_AUTH_DISABLED', False)
    monkeypatch.setattr(config, 'TINO_CLOUDFLARE_ACCESS_ENABLED', False)
    request = Request(
        {
            'type': 'http',
            'method': 'GET',
            'path': '/api/me',
            'headers': [],
            'query_string': b'',
            'scheme': 'https',
            'server': ('tino.example.com', 443),
            'client': ('127.0.0.1', 12345),
            'root_path': '',
            'session': {
                'user': {
                    'username': 'oidc-user',
                    'email': 'oidc-user@example.com',
                    'groups': ['writers'],
                },
            },
        },
    )

    user = await get_current_user(request)

    assert user.username == 'oidc-user'
    assert user.groups == ['writers']


@pytest.mark.anyio
async def test_access_disabled_keeps_api_key_identity(monkeypatch):
    class StubApiKeyService:
        @staticmethod
        def verify(token):
            assert token == 'tino_test'
            return {
                'id': 'test-key',
                'label': 'test',
                'access': {'paper': 'editor'},
            }

    monkeypatch.setattr(config, 'TINO_AUTH_DISABLED', False)
    monkeypatch.setattr(config, 'TINO_CLOUDFLARE_ACCESS_ENABLED', False)
    auth_module = importlib.import_module('tino.auth')
    monkeypatch.setattr(auth_module, '_api_key_service', StubApiKeyService())
    request = Request(
        {
            'type': 'http',
            'method': 'GET',
            'path': '/api/me',
            'headers': [(b'authorization', b'Bearer tino_test')],
            'query_string': b'',
            'scheme': 'https',
            'server': ('tino.example.com', 443),
            'client': ('127.0.0.1', 12345),
            'root_path': '',
            'session': {},
        },
    )

    user = await get_current_user(request)

    assert user.username == 'apikey:test-key'
    assert user.api_key_access == {'paper': 'editor'}
