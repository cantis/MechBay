from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def load_or_create_secret_key(path: Path) -> str:
    """Return the key saved at path, first generating one if there is none."""
    try:
        key = path.read_text(encoding='utf-8').strip()
    except FileNotFoundError:
        key = ''
    if not key:
        key = secrets.token_hex(32)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(key, encoding='utf-8')
    return key


class Config:
    # Unset values are filled in by create_app.
    SECRET_KEY = os.environ.get('SECRET_KEY')
    WTF_CSRF_SECRET_KEY = os.environ.get('WTF_CSRF_SECRET_KEY')
    SECRET_KEY_PATH = Path.home() / 'AppData' / 'Roaming' / 'MechBay' / 'secret_key'
    WTF_CSRF_ENABLED = True
    DEBUG = os.environ.get('DEBUG', '').lower() in ('1', 'true', 'yes')
    # Database URL, default to the Windows AppData location.
    # For development or custom location, set DATABASE_URL environment variable
    _db_path = Path.home() / 'AppData' / 'Roaming' / 'MechBay' / 'mechbay.db'

    DATABASE_URL = os.environ.get('DATABASE_URL', f'sqlite:///{_db_path.as_posix()}')
    JSON_SORT_KEYS = False
    APPLICATION_ROOT = os.environ.get('APPLICATION_ROOT', '/')
    TRUST_PROXY_HEADERS = os.environ.get('TRUST_PROXY_HEADERS', '').lower() in ('1', 'true', 'yes')
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024  # 10 MB upload limit


class TestingConfig(Config):
    TESTING = True
    WTF_CSRF_ENABLED = False
    # Use in-memory SQLite for tests
    DATABASE_URL = 'sqlite+pysqlite:///:memory:'
