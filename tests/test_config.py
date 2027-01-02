from __future__ import annotations

import tomllib
from pathlib import Path

from app import create_app
from app.config import load_or_create_secret_key

IN_MEMORY = {"TESTING": True, "DATABASE_URL": "sqlite+pysqlite:///:memory:"}


def test_create_app_allows_missing_secret_key(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)

    app = create_app(IN_MEMORY)

    assert app.config["TESTING"] is True


def test_secret_key_is_generated_once_and_reused(tmp_path):
    path = tmp_path / "MechBay" / "secret_key"

    first = load_or_create_secret_key(path)

    assert len(first) == 64
    assert load_or_create_secret_key(path) == first


def test_app_reports_the_project_version():
    """The installed app shows this, so an update can be confirmed."""
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]

    app = create_app(IN_MEMORY)

    assert app.config["VERSION"] == project["version"]
