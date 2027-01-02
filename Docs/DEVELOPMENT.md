# MechBay Development Guide

## Prerequisites

- Python 3.13 or higher
- [uv](https://github.com/astral-sh/uv) package manager
- Git
- Windows (MechBay is an installed Windows app; data lives in `%APPDATA%\MechBay`)
- [Inno Setup 6](https://jrsoftware.org/isinfo.php) to build the installer (`winget install JRSoftware.InnoSetup`)

## Initial Setup

```powershell
# Clone and enter project
git clone https://github.com/cantis/MechBay.git
cd MechBay

# Install dependencies
uv sync

# Create database tables
uv run python -m app.migrations

# (Optional) Load demo data
uv run python -m app.seed

# Start development server
uv run python main.py
```

The development server starts on `http://127.0.0.1:5001` (debug=True).

## Environment Variables

No `.env` file is needed. Every variable is optional; to set one during development, use a `.env` file in the project root.

| Variable               | Default                                   | Description                                              |
|------------------------|-------------------------------------------|----------------------------------------------------------|
| `SECRET_KEY`           | Generated and saved on first start        | Flask session signing key                                |
| `WTF_CSRF_SECRET_KEY`  | Falls back to `SECRET_KEY`                | CSRF token signing key                                   |
| `DATABASE_URL`         | `sqlite:///%APPDATA%/MechBay/mechbay.db`  | SQLAlchemy connection string                             |
| `DEBUG`                | `false`                                   | Enables Flask debug mode and colourized logs             |
| `APPLICATION_ROOT`     | `/`                                       | Path prefix when hosted behind a reverse proxy           |
| `TRUST_PROXY_HEADERS`  | `false`                                   | Set `true` only behind a trusted reverse proxy           |

> If `SECRET_KEY` is not set, MechBay generates one on first start and keeps it in `%APPDATA%\MechBay\secret_key`.

The installed app needs no `.env`. To override a setting, create one in `%LOCALAPPDATA%\Programs\MechBay`.

See `.env.example` for a template of the common ones.

## Database Operations

### Schema creation

```powershell
uv run python -m app.migrations
```

Creates all tables using `Base.metadata.create_all()`. Also runs automatically on app startup via `init_db()`. There is **no Alembic**; schema changes require manual `ALTER` statements or dropping and recreating the database.

### Seed data

```powershell
uv run python -m app.seed
```

Populates the database with:
- 2 sample miniatures (Warhammer WHM-6R, Banshee BNC-3E)
- 6 lance templates (Command, Assault, Heavy, Fire Support, Recon, Battle)

**Auto-seeding**: Removed. Use **File → Load sample data…** or `uv run python -m app.seed`. On startup, `restore_session()` reloads a linked `.mechbay` file when the database is empty.

## Running Tests and Lint

```powershell
# Run all tests
uv run pytest -q

# Unit tests only (fast)
uv run pytest tests/*_unit.py -v

# Integration tests only
uv run pytest tests/ -m slow

# Lint with ruff
uv run ruff check .

# Type check with ty
uv run ty check

# Coverage report
uv run pytest --cov=app
```

See `docs/TESTING.md` for full test conventions, fixture descriptions, and parallel execution.

## Build and Packaging

```powershell
.\Build-Installer.ps1            # bump the patch version and build
.\Build-Installer.ps1 -NoBump    # rebuild the current version
```

PyInstaller (`mechbay.spec`) builds `dist\MechBay\`, and Inno Setup (`installer\MechBay.iss`)
packages it as `dist\MechBay-Setup-X.Y.Z.exe`. Running that installer on a PC that has MechBay
updates it in place; see the README. Keep the `AppId` in the `.iss` file unchanged, or updates
will install a second copy.

## Linting, Type Checking and Code Style

`ty` is configured in `pyproject.toml` and runs in CI, where warnings also fail the build. Tests
skip the rules that mostly flag services returning `None`. To silence a single line, use
`# ty: ignore[rule-name]`.

```powershell
# Check all Python files
uv run ruff check .

# Auto-fix fixable issues
uv run ruff check . --fix
```

Python-specific conventions (typing, model layout, service responsibilities) are in `.github/instructions/python.instructions.md`.
