import logging

import pytest

from tino import config


def configure_paths(monkeypatch, tmp_path):
    data_dir = tmp_path / 'data'
    bucket_dir = data_dir / 'buckets'
    package_dir = data_dir / 'packages'
    font_dir = data_dir / 'fonts'
    for path in (data_dir, bucket_dir, package_dir, font_dir):
        path.mkdir(parents=True)
    monkeypatch.setattr(config, 'TINO_DATA_DIR', data_dir)
    monkeypatch.setattr(config, 'TINO_BUCKET_DIR', bucket_dir)
    monkeypatch.setattr(config, 'TINO_PACKAGE_DIR', package_dir)
    monkeypatch.setattr(config, 'TINO_FONT_DIR', font_dir)
    monkeypatch.setattr(config, 'TINO_BASE_URL', 'https://tino.example.org')
    monkeypatch.setattr(config, 'TINO_ADMIN_GROUPS', {'admins'})
    monkeypatch.setattr(config, 'TINO_DEFAULT_ROLE', 'committer')
    monkeypatch.setattr(config, 'TINO_MCP_ENABLED', False)


def configure_access(monkeypatch):
    monkeypatch.setattr(config, 'TINO_AUTH_DISABLED', False)
    monkeypatch.setattr(config, 'TINO_CLOUDFLARE_ACCESS_ENABLED', True)
    monkeypatch.setattr(
        config,
        'TINO_CLOUDFLARE_TEAM_DOMAIN',
        'https://example-team.cloudflareaccess.com',
    )
    monkeypatch.setattr(config, 'TINO_CLOUDFLARE_ACCESS_AUD', 'access-audience')
    monkeypatch.setattr(config, 'TINO_ADMIN_EMAILS', {'owner@example.com'})
    monkeypatch.setattr(config, 'TINO_OIDC_DISCOVERY_URL', None)
    monkeypatch.setattr(config, 'TINO_OIDC_CLIENT_SECRET', None)


def test_access_mode_requires_all_access_settings(tmp_path, monkeypatch, caplog):
    configure_paths(monkeypatch, tmp_path)
    configure_access(monkeypatch)
    monkeypatch.setattr(config, 'TINO_CLOUDFLARE_TEAM_DOMAIN', None)
    monkeypatch.setattr(config, 'TINO_CLOUDFLARE_ACCESS_AUD', None)
    monkeypatch.setattr(config, 'TINO_ADMIN_EMAILS', set())

    with caplog.at_level(logging.CRITICAL), pytest.raises(SystemExit):
        config.sanity_checks()

    messages = caplog.text
    assert 'TINO_CLOUDFLARE_TEAM_DOMAIN' in messages
    assert 'TINO_CLOUDFLARE_ACCESS_AUD' in messages
    assert 'TINO_ADMIN_EMAILS' in messages


@pytest.mark.parametrize(
    ('auth_disabled', 'oidc_url', 'mcp_enabled'),
    [
        (True, None, False),
        (False, 'https://idp.example/.well-known/openid-configuration', False),
        (False, None, True),
    ],
)
def test_access_mode_rejects_incompatible_modes(
    tmp_path,
    monkeypatch,
    caplog,
    auth_disabled,
    oidc_url,
    mcp_enabled,
):
    configure_paths(monkeypatch, tmp_path)
    configure_access(monkeypatch)
    monkeypatch.setattr(config, 'TINO_AUTH_DISABLED', auth_disabled)
    monkeypatch.setattr(config, 'TINO_OIDC_DISCOVERY_URL', oidc_url)
    monkeypatch.setattr(config, 'TINO_MCP_ENABLED', mcp_enabled)

    with caplog.at_level(logging.CRITICAL), pytest.raises(SystemExit):
        config.sanity_checks()

    assert 'TINO_CLOUDFLARE_ACCESS_ENABLED' in caplog.text


def test_valid_access_mode_passes_sanity_checks(tmp_path, monkeypatch):
    configure_paths(monkeypatch, tmp_path)
    configure_access(monkeypatch)

    config.sanity_checks()
