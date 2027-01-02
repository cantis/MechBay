from __future__ import annotations

import sqlite3

from app import create_app


def test_old_database_is_backed_up_and_upgraded(tmp_path):
    path = tmp_path / "mechbay.db"
    url = f"sqlite:///{path.as_posix()}"
    create_app({"TESTING": True, "DATABASE_URL": url})
    # Recreate the old shape: integer unit ids and the retired site's numbers.
    con = sqlite3.connect(path)
    (ddl,) = con.execute(
        "SELECT sql FROM sqlite_master WHERE name = 'alpha_strike_assignments'"
    ).fetchone()
    assert "mul_unit_id VARCHAR(16)" in ddl
    con.execute("DROP TABLE alpha_strike_assignments")
    con.execute(ddl.replace("mul_unit_id VARCHAR(16)", "mul_unit_id INTEGER"))
    con.execute(
        "INSERT INTO alpha_strike_assignments (id, force_miniature_id, mul_unit_id, variant, "
        "class_name, tonnage, point_value, unit_type_id, unit_type_name, display_name, "
        "mul_snapshot_json, assigned_at) VALUES (1, 1, 7495, 'WSP-5A', 'Wasp', 20, 17, 18, "
        "'BattleMech', 'Wasp WSP-5A', '{}', '2026-01-01 00:00:00')"
    )
    con.execute(
        "INSERT INTO alpha_strike_forces (force_id, mul_faction_id, mul_era_id, faction_name, "
        "era_name, fudge_percent, created_at, updated_at) VALUES "
        "(1, 29, 257, 'Federated Suns', 'ilClan', 2, "
        "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"
    )
    con.commit()
    con.close()

    create_app({"TESTING": True, "DATABASE_URL": url})

    con = sqlite3.connect(path)
    unit = con.execute(
        "SELECT mul_unit_id, unit_type_id, typeof(mul_unit_id) FROM alpha_strike_assignments"
    ).fetchone()
    filters = con.execute("SELECT mul_faction_id, mul_era_id FROM alpha_strike_forces").fetchone()
    con.close()
    assert unit == ("7495", 1, "text")
    assert filters == (29, 13)
    assert len(list(tmp_path.glob("mechbay.db.pre-mul-*.bak"))) == 1
