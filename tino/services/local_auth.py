'''Local username/password authentication backed by a YAML user file.'''

from base64 import urlsafe_b64decode, urlsafe_b64encode
from hashlib import pbkdf2_hmac
from hmac import compare_digest
from pathlib import Path
from secrets import token_bytes

import yaml

from ..models import User

SCHEME = 'pbkdf2_sha256'
DEFAULT_ITERATIONS = 600_000
SALT_BYTES = 16


def hash_password(password: str, *, iterations: int = DEFAULT_ITERATIONS,
                  salt: bytes | None = None) -> str:
    '''Return a PBKDF2-SHA256 password hash for storage in users.yml.'''
    actual_salt = salt or token_bytes(SALT_BYTES)
    digest = pbkdf2_hmac('sha256', password.encode(), actual_salt, iterations)
    return (
        f'{SCHEME}${iterations}'
        f'${urlsafe_b64encode(actual_salt).decode()}'
        f'${urlsafe_b64encode(digest).decode()}'
    )


def verify_password(password: str, encoded: str) -> bool:
    '''Verify a plaintext password against a stored PBKDF2-SHA256 hash.'''
    try:
        scheme, iterations_raw, salt_raw, digest_raw = encoded.split('$', 3)
        if scheme != SCHEME:
            return False
        iterations = int(iterations_raw)
        salt = urlsafe_b64decode(salt_raw.encode())
        expected = urlsafe_b64decode(digest_raw.encode())
    except (TypeError, ValueError):
        return False

    actual = pbkdf2_hmac('sha256', password.encode(), salt, iterations)
    return compare_digest(actual, expected)


class LocalUserService:
    '''Authenticate local users from a YAML file.'''

    def __init__(self, path: Path):
        self.path = path

    def authenticate(self, username: str, password: str) -> User | None:
        '''Return the matching user when credentials are valid, else None.'''
        record = self._user_record(username)
        if not record:
            return None

        password_hash = record.get('password_hash', '')
        if not verify_password(password, password_hash):
            return None

        return User(
            username=record['username'],
            email=record.get('email', ''),
            groups=list(record.get('groups', [])),
        )

    def _user_record(self, username: str) -> dict | None:
        data = yaml.safe_load(self.path.read_text()) or {}
        for record in data.get('users', []):
            if record.get('username') == username:
                return record
        return None
