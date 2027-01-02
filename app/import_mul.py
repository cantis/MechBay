"""Import a Master Unit List data file: ``python -m app.import_mul path/to/mul-data.json``."""

from __future__ import annotations

import sys
from pathlib import Path

from flask import Flask

from .config import Config


def main(path: str) -> None:
    app = Flask(__name__)
    app.config.from_object(Config())

    from .extensions import init_db
    from .services.mul_import_service import import_bundle

    init_db(app)
    result = import_bundle(Path(path).read_bytes())
    print(f"Imported {result.units} units")
    if result.unknown_factions:
        print(f"Factions not in the app's list: {', '.join(result.unknown_factions)}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m app.import_mul path/to/mul-data.json")
    main(sys.argv[1])
