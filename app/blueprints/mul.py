"""Master Unit List data: import the unit file and save card stats."""

from __future__ import annotations

from pathlib import Path

from flask import (
    Blueprint,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from ..services import (
    mul_card_service,
    mul_fetch_service,
    mul_import_service,
    mul_service,
)

bp = Blueprint("mul", __name__, url_prefix="/mul")


@bp.app_context_processor
def fetch_availability() -> dict[str, bool]:
    return {"mul_fetch_available": mul_fetch_service.is_available()}


@bp.route("/")
def index():
    bookmarklet = Path(current_app.static_folder or "", "js", "mul_bookmarklet.js")
    return render_template(
        "mul/index.html",
        has_data=mul_service.has_data(),
        missing=mul_card_service.missing_cards(),
        saved=mul_card_service.saved_cards(),
        bookmarklet=bookmarklet.read_text(encoding="utf-8"),
    )


@bp.route("/import", methods=["POST"])
def import_data():
    upload = request.files.get("data_file")
    if not upload or not upload.filename:
        flash("Choose the mul-data.json file to import", "danger")
        return redirect(url_for("mul.index"))
    try:
        result = mul_import_service.import_bundle(upload.read())
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("mul.index"))
    _flash_import(result)
    return redirect(url_for("mul.index"))


@bp.route("/update-units", methods=["POST"])
def update_units():
    try:
        result = mul_fetch_service.update_unit_list()
    except (ValueError, RuntimeError) as exc:
        if request.is_json:
            status = 409 if isinstance(exc, mul_fetch_service.FetchBusyError) else 400
            return jsonify({"success": False, "error": str(exc), "data": None}), status
        flash(str(exc), "danger")
        return redirect(url_for("mul.index"))

    _flash_import(result)
    if request.is_json:
        return jsonify({"success": True, "error": None, "data": {"units": result.units}})
    return redirect(url_for("mul.index"))


def _flash_import(result: mul_import_service.ImportResult) -> None:
    flash(f"Imported {result.units} units", "success")
    if result.unknown_factions:
        flash(f"Factions not yet in MechBay: {', '.join(result.unknown_factions)}", "warning")


@bp.route("/card-stats", methods=["POST"])
def save_card_stats():
    data = request.get_json(silent=True) or request.form
    try:
        saved = mul_card_service.save_from_paste(
            str(data.get("paste") or ""),
            expected_unit_id=str(data.get("unit_id") or "") or None,
        )
    except ValueError as exc:
        if request.is_json:
            return jsonify({"success": False, "error": str(exc), "data": None}), 400
        flash(str(exc), "danger")
        return redirect(url_for("mul.index"))

    flash(f"Saved card stats for {saved.name}", "success")
    if saved.warning:
        flash(saved.warning, "warning")
    if request.is_json:
        return jsonify(
            {
                "success": True,
                "error": None,
                "data": {"unit_id": saved.unit_id, "warning": saved.warning},
            }
        )
    return redirect(url_for("mul.index"))


@bp.route("/card-stats/<unit_id>/fetch", methods=["POST"])
def fetch_card_stats(unit_id: str):
    try:
        saved = mul_fetch_service.fetch_card_stats(unit_id)
    except (ValueError, RuntimeError) as exc:
        if request.is_json:
            status = 409 if isinstance(exc, mul_fetch_service.FetchBusyError) else 400
            return jsonify({"success": False, "error": str(exc), "data": None}), status
        flash(str(exc), "danger")
        return redirect(url_for("mul.index"))

    flash(f"Saved card stats for {saved.name}", "success")
    if saved.warning:
        flash(saved.warning, "warning")
    if request.is_json:
        return jsonify(
            {
                "success": True,
                "error": None,
                "data": {"unit_id": saved.unit_id, "warning": saved.warning},
            }
        )
    return redirect(url_for("mul.index"))


@bp.route("/card-stats/<unit_id>", methods=["GET", "POST"])
def manual_card_stats(unit_id: str):
    try:
        unit = mul_service.get_unit_snapshot(mul_service.parse_unit_id(unit_id))
    except ValueError as exc:
        if request.is_json:
            return jsonify({"success": False, "error": str(exc), "data": None}), 404
        flash(str(exc), "danger")
        return redirect(url_for("mul.index"))

    error = None
    if request.method == "POST":
        data = request.get_json(silent=True) or request.form
        try:
            saved = mul_card_service.save_manual(unit_id, data)
        except ValueError as exc:
            error = str(exc)
            if request.is_json:
                return jsonify({"success": False, "error": error, "data": None}), 400
            flash(error, "danger")
        else:
            flash(f"Saved card stats for {saved.name}", "success")
            if request.is_json:
                return jsonify(
                    {"success": True, "error": None, "data": {"unit_id": saved.unit_id}}
                )
            return redirect(url_for("mul.index"))

    return render_template(
        "mul/card_form.html",
        unit=unit,
        url=mul_service.unit_page_url(unit_id),
        values=request.form if error else mul_card_service.form_values(unit_id),
    )
