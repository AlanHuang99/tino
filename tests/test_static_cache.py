from fastapi.testclient import TestClient

from tino import config
from tino.app import create_app


def test_frontend_assets_require_revalidation(monkeypatch):
    monkeypatch.setattr(config, 'TINO_AUTH_DISABLED', True)
    client = TestClient(create_app())

    response = client.get('/js/app.js')

    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-cache'


def test_dynamic_theme_requires_revalidation(monkeypatch):
    monkeypatch.setattr(config, 'TINO_AUTH_DISABLED', True)
    client = TestClient(create_app())

    response = client.get('/api/theme.css')

    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-cache'
