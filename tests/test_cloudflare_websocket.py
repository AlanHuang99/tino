import importlib

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tino import config
from tino.app import create_app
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


def create_bucket_and_file(client):
    assert client.post(
        '/api/buckets',
        json={'slug': 'paper', 'name': 'Paper'},
        headers=HEADER,
    ).status_code == 201
    assert client.post(
        '/api/buckets/paper/files',
        json={'path': 'main.typ', 'content': 'Hello'},
        headers=HEADER,
    ).status_code == 201


def test_collaboration_websocket_uses_access_identity(access_app):
    app, stub, _ = access_app
    with TestClient(app) as client:
        create_bucket_and_file(client)
        with client.websocket_connect(
            '/api/buckets/paper/collab/main.typ',
            headers=HEADER,
        ):
            pass

    assert stub.assertions[-1] == 'valid-assertion'


def test_events_websocket_uses_access_identity(access_app):
    app, stub, _ = access_app
    with TestClient(app) as client:
        create_bucket_and_file(client)
        with client.websocket_connect(
            '/api/buckets/paper/events',
            headers=HEADER,
        ):
            pass

    assert stub.assertions[-1] == 'valid-assertion'


@pytest.mark.parametrize(
    'path',
    [
        '/api/buckets/paper/collab/main.typ',
        '/api/buckets/paper/events',
    ],
)
def test_websocket_without_valid_access_assertion_closes_4401(access_app, path):
    app, _, _ = access_app
    with TestClient(app) as client:
        create_bucket_and_file(client)
        with pytest.raises(WebSocketDisconnect) as caught:
            with client.websocket_connect(path):
                pass

    assert caught.value.code == 4401
