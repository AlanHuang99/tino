import json
from base64 import urlsafe_b64encode
from hashlib import pbkdf2_hmac

import git
import pytest
import yaml
from fastapi.testclient import TestClient

from tino import config
from tino.app import create_app
from tino.dependencies import get_bucket_service, get_collab_manager, get_compiler_service, \
    get_file_service, get_font_service, get_git_service, get_search_service, \
    get_review_service, get_template_service


@pytest.fixture(autouse=True)
def app_config(tmp_path, monkeypatch):
    data_dir = tmp_path / 'data'
    bucket_dir = data_dir / 'buckets'
    package_dir = data_dir / 'packages'
    font_dir = data_dir / 'fonts'
    for path in (data_dir, bucket_dir, package_dir, font_dir):
        path.mkdir(parents=True)

    monkeypatch.setattr(config, 'TINO_AUTH_DISABLED', True)
    monkeypatch.setattr(config, 'TINO_BASE_URL', 'http://localhost:8000')
    monkeypatch.setattr(config, 'TINO_DATA_DIR', data_dir)
    monkeypatch.setattr(config, 'TINO_BUCKET_DIR', bucket_dir)
    monkeypatch.setattr(config, 'TINO_PACKAGE_DIR', package_dir)
    monkeypatch.setattr(config, 'TINO_FONT_DIR', font_dir)

    for factory in (
        get_bucket_service,
        get_collab_manager,
        get_compiler_service,
        get_file_service,
        get_font_service,
        get_git_service,
        get_review_service,
        get_search_service,
        get_template_service,
    ):
        factory.cache_clear()

    yield bucket_dir

    for factory in (
        get_bucket_service,
        get_collab_manager,
        get_compiler_service,
        get_file_service,
        get_font_service,
        get_git_service,
        get_review_service,
        get_search_service,
        get_template_service,
    ):
        factory.cache_clear()


@pytest.fixture
def client(app_config):
    app = create_app()
    return TestClient(app)


def create_bucket_with_file(client, slug='paper', path='main.typ'):
    response = client.post('/api/buckets', json={'slug': slug, 'name': 'Paper'})
    assert response.status_code == 201

    response = client.post(
        f'/api/buckets/{slug}/files',
        json={'path': path, 'content': 'Hello world\nSecond line\n'},
    )
    assert response.status_code == 201


def comment_payload(path='main.typ'):
    return {
        'anchor': {
            'column': 1,
            'end_column': 6,
            'end_line': 1,
            'from_offset': 0,
            'line': 1,
            'quote': 'Hello',
            'to_offset': 5,
        },
        'body': 'Clarify this opening.',
        'path': path,
    }


def password_hash(password, salt=b'test-salt', iterations=1000):
    digest = pbkdf2_hmac('sha256', password.encode(), salt, iterations)
    return (
        'pbkdf2_sha256'
        f'${iterations}'
        f'${urlsafe_b64encode(salt).decode()}'
        f'${urlsafe_b64encode(digest).decode()}'
    )


def test_comment_thread_lifecycle(client, app_config):
    create_bucket_with_file(client)

    response = client.post('/api/buckets/paper/comments', json=comment_payload())

    assert response.status_code == 201
    created = response.json()
    thread_id = created['id']
    assert created['path'] == 'main.typ'
    assert created['anchor']['quote'] == 'Hello'
    assert created['status'] == 'open'
    assert created['created_by'] == 'tino'
    assert created['messages'][0]['body'] == 'Clarify this opening.'

    response = client.get('/api/buckets/paper/comments?path=main.typ')

    assert response.status_code == 200
    threads = response.json()
    assert [thread['id'] for thread in threads] == [thread_id]

    response = client.post(
        f'/api/buckets/paper/comments/{thread_id}/replies',
        json={'body': 'Agreed; this needs context.'},
    )

    assert response.status_code == 200
    replied = response.json()
    assert [message['body'] for message in replied['messages']] == [
        'Clarify this opening.',
        'Agreed; this needs context.',
    ]

    response = client.patch(
        f'/api/buckets/paper/comments/{thread_id}',
        json={'status': 'resolved'},
    )

    assert response.status_code == 200
    resolved = response.json()
    assert resolved['status'] == 'resolved'
    assert resolved['resolved_by'] == 'tino'
    assert resolved['resolved_at']

    response = client.get('/api/buckets/paper/comments?path=main.typ')

    assert response.status_code == 200
    assert response.json() == []

    response = client.get('/api/buckets/paper/comments?path=main.typ&status=all')

    assert response.status_code == 200
    assert response.json()[0]['id'] == thread_id

    store = app_config / 'paper' / '.tino' / 'comments.json'
    data = json.loads(store.read_text())
    assert data['version'] == 1
    assert data['threads'][0]['id'] == thread_id

    repo = git.Repo(app_config / 'paper')
    tracked = repo.git.ls_tree('-r', '--name-only', 'HEAD').splitlines()
    assert '.tino/comments.json' in tracked
    assert 'Tino-Meta: true' in repo.head.commit.message


def test_comment_reply_can_target_individual_message(client):
    create_bucket_with_file(client)

    response = client.post('/api/buckets/paper/comments', json=comment_payload())

    assert response.status_code == 201
    thread = response.json()
    thread_id = thread['id']
    first_message_id = thread['messages'][0]['id']
    assert thread['messages'][0]['reply_to_message_id'] is None

    response = client.post(
        f'/api/buckets/paper/comments/{thread_id}/replies',
        json={'body': 'Thread-level reply.'},
    )

    assert response.status_code == 200
    thread = response.json()
    second_message_id = thread['messages'][1]['id']
    assert thread['messages'][1]['reply_to_message_id'] is None

    response = client.post(
        f'/api/buckets/paper/comments/{thread_id}/replies',
        json={'body': 'Replying to the first note.', 'reply_to_message_id': first_message_id},
    )

    assert response.status_code == 200
    thread = response.json()
    assert thread['messages'][2]['reply_to_message_id'] == first_message_id

    response = client.post(
        f'/api/buckets/paper/comments/{thread_id}/replies',
        json={'body': 'Stale target.', 'reply_to_message_id': 'missing-message'},
    )

    assert response.status_code == 404
    assert response.json()['detail'] == 'Message not found'

    response = client.get('/api/buckets/paper/comments?path=main.typ')

    assert response.status_code == 200
    thread = response.json()[0]
    assert [message['reply_to_message_id'] for message in thread['messages']] == [
        None,
        None,
        first_message_id,
    ]
    assert [message['id'] for message in thread['messages']][1] == second_message_id


def test_comment_rejects_invalid_anchor_path(client):
    create_bucket_with_file(client)

    payload = comment_payload('../secret.typ')
    response = client.post('/api/buckets/paper/comments', json=payload)

    assert response.status_code == 400
    assert response.json()['detail'] == 'Invalid comment path'


def test_noauth_bucket_events_websocket_connects(client):
    create_bucket_with_file(client)

    with client.websocket_connect('/api/buckets/paper/events') as websocket:
        websocket.close()


def test_noauth_collab_websocket_connects(client):
    create_bucket_with_file(client)

    with client.websocket_connect('/api/buckets/paper/collab/main.typ') as websocket:
        websocket.close()


def test_local_login_sets_authenticated_session(app_config, monkeypatch):
    data_dir = app_config.parent
    users_file = data_dir / 'users.yml'
    users_file.write_text(yaml.safe_dump({
        'users': [{
            'email': 'user1@localhost',
            'groups': ['admins'],
            'password_hash': password_hash('user1pw'),
            'username': 'user1',
        }],
    }))

    monkeypatch.setattr(config, 'TINO_AUTH_DISABLED', False)
    monkeypatch.setattr(config, 'TINO_LOCAL_AUTH_ENABLED', True, raising=False)
    monkeypatch.setattr(config, 'TINO_LOCAL_USERS_FILE', users_file, raising=False)
    monkeypatch.setattr(config, 'TINO_OIDC_DISCOVERY_URL', None)

    with TestClient(create_app()) as local_client:
        response = local_client.get('/api/me')
        assert response.status_code == 401

        response = local_client.post(
            '/login',
            data={'password': 'user1pw', 'username': 'user1'},
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers['location'] == '/'

        response = local_client.get('/api/me')
        assert response.status_code == 200
        assert response.json()['username'] == 'user1'
        assert response.json()['groups'] == ['admins']
        assert response.json()['is_admin'] is True
