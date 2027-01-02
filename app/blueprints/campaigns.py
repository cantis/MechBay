from __future__ import annotations

import structlog
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from ..services import (
    aces_pilot_rules,
    aces_pilot_service,
    aces_sortie_service,
    after_action_service,
    campaign_service,
    contract_service,
    force_service,
    mul_service,
)
from ..services.campaign_service import (
    CAMPAIGN_STATUSES,
    DEFAULT_OPENING_WARCHEST,
    DEFAULT_PILOT_GUNNERY,
    DEFAULT_PILOT_PILOTING,
    PILOT_STATUSES,
    UNIT_CONDITIONS,
)
from ..services.miniature_service import get_all_miniatures

logger = structlog.get_logger()

bp = Blueprint("campaigns", __name__, url_prefix="/campaigns")


def _optional_int(value: str | None) -> int | None:
    if value is None:
        return None
    cleaned = value.strip()
    if cleaned == "":
        return None
    return int(cleaned)


def _back_to(campaign_id: int | None):
    """Return to the Roster page when the action started there, else the campaign page."""
    if campaign_id is None:
        return redirect(url_for("campaigns.list_campaigns"))
    from_roster = request.form.get("return_to") == "roster"
    endpoint = "campaigns.roster" if from_roster else "campaigns.detail"
    return redirect(url_for(endpoint, id=int(campaign_id)))


def _campaign_view_context(campaign) -> dict:
    context = {
        "campaign": campaign,
        "month_label": campaign_service.campaign_month_label(campaign),
        "location_label": campaign_service.location_display(campaign),
        "is_aces": campaign.ruleset == "aces",
        "missing_units": campaign_service.missing_miniature_units(campaign),
        "statuses": CAMPAIGN_STATUSES,
        "conditions": UNIT_CONDITIONS,
        "pilot_statuses": PILOT_STATUSES,
        "inventory": get_all_miniatures(),
        "generic_as_skill": campaign_service.GENERIC_AS_SKILL,
        "default_pilot_gunnery": DEFAULT_PILOT_GUNNERY,
        "default_pilot_piloting": DEFAULT_PILOT_PILOTING,
        "repair_orders": after_action_service.get_repair_orders(campaign.id),
        "open_repair_statuses": after_action_service.OPEN_REPAIR_STATUSES,
    }
    if campaign.ruleset == "aces":
        context["aces_summary"] = campaign_service.get_aces_force_summary(campaign.id)
        context["timeline"] = aces_sortie_service.get_campaign_timeline(campaign.id)
        context["campaign_state"] = aces_sortie_service.get_campaign_state(campaign.id)
        context["units_missing_pv"] = campaign_service.get_units_missing_pv(campaign.id)
        context["pilot_types"] = aces_pilot_rules.PILOT_TYPES
        context["current_keywords"] = aces_sortie_service.get_current_keywords(campaign.id)
        context["aces_sorties"] = aces_sortie_service.list_aces_sorties(campaign.id)
        context["replay_required"] = aces_sortie_service.get_replay_required(campaign.id)
        context["next_steps"] = next(
            (s["next_steps"] for s in reversed(context["aces_sorties"]) if s["next_steps"]),
            None,
        )
        context["pilot_limits"] = {
            "min": aces_pilot_rules.MIN_NAMED_PILOTS,
            "max": aces_pilot_rules.MAX_NAMED_PILOTS,
            "recommended": aces_pilot_rules.RECOMMENDED_NAMED_PILOTS,
            "starting_sp": aces_pilot_rules.STARTING_PILOT_SP,
        }
        context["pilot_thresholds"] = aces_pilot_rules.thresholds_payload()
    else:
        context["contracts"] = contract_service.get_contracts_for_campaign(campaign.id)
        context["active_contract"] = contract_service.get_active_contract(campaign.id)
        context["next_contract_number"] = contract_service.next_contract_number(campaign.id)
    return context


@bp.route("")
def list_campaigns():
    campaigns = campaign_service.get_all_campaigns()
    active_campaign = campaign_service.get_active_campaign()
    forces = force_service.get_all_forces()
    return render_template(
        "campaigns/list.html",
        campaigns=campaigns,
        active_campaign=active_campaign,
        forces=forces,
        statuses=CAMPAIGN_STATUSES,
        default_opening_warchest=DEFAULT_OPENING_WARCHEST,
        sortie_stats=aces_sortie_service.sortie_stats_by_campaign(
            [c.id for c in campaigns if c.ruleset == "aces"]
        ),
    )


@bp.route("/create", methods=["POST"])
def create():
    name = request.form.get("name", "").strip()
    force_id_raw = request.form.get("force_id", "").strip()
    if not name:
        flash("Campaign name is required", "danger")
        return redirect(url_for("campaigns.list_campaigns"))
    if not force_id_raw:
        flash("A saved Force is required to create a Campaign", "danger")
        return redirect(url_for("campaigns.list_campaigns"))
    ruleset = (request.form.get("ruleset") or "chaos").strip()
    is_aces = ruleset == "aces"
    # Chaos needs a strategic calendar; Aces is Sortie-based and has none.
    if not is_aces and (
        not (request.form.get("starting_bt_year") or "").strip()
        or not (request.form.get("starting_bt_month") or "").strip()
    ):
        flash("Starting year and month are required", "danger")
        return redirect(url_for("campaigns.list_campaigns"))

    try:
        force_id = int(force_id_raw)
        scale = int(request.form.get("scale") or 1)
        reputation = int(request.form.get("reputation") or 1)
        starting_bt_year = None if is_aces else int(request.form.get("starting_bt_year") or "")
        starting_bt_month = None if is_aces else int(request.form.get("starting_bt_month") or "")
        opening_warchest = _optional_int(request.form.get("opening_warchest"))
    except (TypeError, ValueError):
        flash("Invalid campaign values", "danger")
        return redirect(url_for("campaigns.list_campaigns"))

    difficulty = request.form.get("difficulty")

    if ruleset == "aces":
        try:
            campaign = campaign_service.create_aces_campaign(
                force_id,
                name,
                difficulty=difficulty,
                existing_pilot_sp=int(request.form.get("existing_pilot_sp") or 0),
                opening_warchest=opening_warchest,
                status=request.form.get("status", "planning").strip() or "planning",
                notes=request.form.get("notes"),
            )
        except (TypeError, ValueError) as exc:
            flash(str(exc) if isinstance(exc, ValueError) else "Invalid campaign values", "danger")
            return redirect(url_for("campaigns.list_campaigns"))
        flash(
            f"Aces campaign '{campaign.name}' created with a {campaign.warchest_balance} SP "
            "opening Warchest",
            "success",
        )
        return redirect(url_for("campaigns.detail", id=campaign.id))

    try:
        campaign = campaign_service.create_campaign_from_force(
            force_id,
            name,
            ruleset=ruleset,
            difficulty=difficulty,
            scale=scale,
            reputation=reputation,
            status=request.form.get("status", "planning").strip() or "planning",
            starting_bt_year=starting_bt_year,
            starting_bt_month=starting_bt_month,
            current_location=request.form.get("current_location"),
            notes=request.form.get("notes"),
            opening_warchest=opening_warchest,
        )
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("campaigns.list_campaigns"))

    flash(f"Campaign '{campaign.name}' created from {campaign.source_force_name}", "success")
    return redirect(url_for("campaigns.detail", id=campaign.id))


@bp.route("/<int:id>")
def detail(id: int):  # noqa: A002
    campaign = campaign_service.get_campaign_by_id(id)
    if not campaign:
        flash("Campaign not found", "danger")
        return redirect(url_for("campaigns.list_campaigns"))
    return render_template("campaigns/detail.html", **_campaign_view_context(campaign))


@bp.route("/<int:id>/activate", methods=["POST"])
def activate(id: int):  # noqa: A002
    campaign = campaign_service.switch_campaign(id)
    if campaign:
        flash(f"Campaign '{campaign.name}' loaded", "success")
        if request.form.get("return_to") == "detail":
            return redirect(url_for("campaigns.detail", id=campaign.id))
    else:
        flash("Campaign not found", "danger")
    return redirect(url_for("campaigns.list_campaigns"))


@bp.route("/<int:id>/update", methods=["POST"])
def update(id: int):  # noqa: A002
    try:
        current_campaign_month = _optional_int(request.form.get("current_campaign_month"))
        starting_bt_year = _optional_int(request.form.get("starting_bt_year"))
        starting_bt_month = _optional_int(request.form.get("starting_bt_month"))
        scale = _optional_int(request.form.get("scale"))
        reputation = _optional_int(request.form.get("reputation"))
    except (TypeError, ValueError):
        flash("Invalid campaign values", "danger")
        return redirect(url_for("campaigns.detail", id=id))

    try:
        campaign = campaign_service.update_campaign(
            id,
            name=request.form.get("name"),
            status=request.form.get("status") or None,
            current_campaign_month=current_campaign_month,
            starting_bt_year=starting_bt_year,
            starting_bt_month=starting_bt_month,
            current_location=request.form.get("current_location"),
            reputation=reputation,
            scale=scale,
            notes=request.form.get("notes"),
        )
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("campaigns.detail", id=id))

    if not campaign:
        flash("Campaign not found", "danger")
        return redirect(url_for("campaigns.list_campaigns"))
    flash("Campaign updated", "success")
    return redirect(url_for("campaigns.detail", id=id))


@bp.route("/<int:id>/delete", methods=["POST"])
def delete(id: int):  # noqa: A002
    if campaign_service.delete_campaign(id):
        flash("Campaign deleted", "info")
    else:
        flash("Campaign not found", "warning")
    return redirect(url_for("campaigns.list_campaigns"))


@bp.route("/<int:id>/roster")
def roster(id: int):  # noqa: A002
    campaign = campaign_service.get_campaign_by_id(id)
    if not campaign:
        flash("Campaign not found", "danger")
        return redirect(url_for("campaigns.list_campaigns"))
    in_service = [u for u in campaign.units if u.condition not in ("retired", "truly-destroyed")]
    out_of_service = [u for u in campaign.units if u.condition in ("retired", "truly-destroyed")]
    groups = []
    for lance in campaign.lances:
        members = sorted(
            (u for u in in_service if u.campaign_lance_id == lance.id), key=lambda u: u.order
        )
        groups.append(
            {
                "lance": lance,
                "name": lance.name,
                "units": members,
                "pv": sum(u.point_value or 0 for u in members),
            }
        )
    lanceless = sorted(
        (u for u in in_service if u.campaign_lance_id is None), key=lambda u: u.order
    )
    groups.append(
        {
            "lance": None,
            "name": "No lance",
            "units": lanceless,
            "pv": sum(u.point_value or 0 for u in lanceless),
        }
    )
    campaign_state = (
        aces_sortie_service.get_campaign_state(id)
        if campaign.ruleset == "aces"
        else {"can_change_roster": True}
    )
    return render_template(
        "campaigns/roster.html",
        campaign=campaign,
        groups=groups,
        out_of_service=out_of_service,
        total_units=len(in_service),
        total_pv=sum(u.point_value or 0 for u in in_service),
        inventory=get_all_miniatures(),
        campaign_state=campaign_state,
    )


@bp.route("/<int:id>/roster/move", methods=["POST"])
def move_unit(id: int):  # noqa: A002
    """Drag-and-drop endpoint: move a unit between lances and/or reorder a lance."""
    data = request.get_json(silent=True) or {}
    if not campaign_service.get_campaign_by_id(id):
        return jsonify({"success": False, "error": "Campaign not found", "data": None}), 404
    try:
        unit_id = int(data.get("unit_id") or "")
        raw_lance = data.get("lance_id")
        lance_id = int(raw_lance) if raw_lance not in (None, "") else None
        ordered = [int(item) for item in data.get("ordered_ids") or []]
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Invalid move request", "data": None}), 400
    try:
        unit = campaign_service.move_campaign_unit(id, unit_id, lance_id, ordered)
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc), "data": None}), 400
    return jsonify({"success": True, "error": None, "data": unit.to_dict()}), 200


@bp.route("/<int:id>/lances", methods=["POST"])
def add_lance(id: int):  # noqa: A002
    try:
        campaign_service.add_campaign_lance(
            id,
            request.form.get("name", ""),
            special_rules=request.form.get("special_rules"),
        )
        flash("Lance added", "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    return _back_to(id)


@bp.route("/lances/<int:lance_id>/delete", methods=["POST"])
def delete_lance(lance_id: int):
    campaign_id = request.form.get("campaign_id")
    try:
        lance = campaign_service.delete_campaign_lance(lance_id)
        flash(f"Lance '{lance.name}' deleted", "info")
        campaign_id = lance.campaign_id
    except ValueError as exc:
        flash(str(exc), "danger")
    return _back_to(int(campaign_id) if campaign_id else None)


@bp.route("/lances/<int:lance_id>/update", methods=["POST"])
def update_lance(lance_id: int):
    lance = campaign_service.update_campaign_lance(
        lance_id,
        name=request.form.get("name"),
        special_rules=request.form.get("special_rules"),
    )
    campaign_id = request.form.get("campaign_id")
    if not lance:
        flash("Lance not found", "warning")
        return redirect(url_for("campaigns.list_campaigns"))
    flash("Lance updated", "success")
    target_id = lance.campaign_id if not campaign_id else int(campaign_id)
    return _back_to(target_id)


@bp.route("/<int:id>/units", methods=["POST"])
def add_unit(id: int):  # noqa: A002
    try:
        miniature_id = int(request.form.get("miniature_id") or "")
        lance_id = _optional_int(request.form.get("lance_id"))
        campaign_service.add_campaign_unit(
            id,
            miniature_id,
            lance_id=lance_id,
            notes=request.form.get("notes"),
        )
        flash("Campaign unit added", "success")
    except (TypeError, ValueError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else "Invalid unit values", "danger")
    return _back_to(id)


@bp.route("/units/<int:unit_id>/update", methods=["POST"])
def update_unit(unit_id: int):
    is_json = request.is_json
    data = request.get_json(silent=True) or request.form
    campaign_id = data.get("campaign_id")
    available_raw = data.get("available")
    available = None
    if available_raw is not None and available_raw != "":
        available = str(available_raw).lower() in {"1", "true", "on", "yes"}
    is_omni_raw = data.get("is_omni")
    is_omni = None
    if is_omni_raw is not None and is_omni_raw != "":
        is_omni = str(is_omni_raw).lower() in {"1", "true", "on", "yes"}
    lance_id: int | None | object = ...
    if "lance_id" in data:
        try:
            lance_id = _optional_int(str(data.get("lance_id") or ""))
        except (TypeError, ValueError):
            flash("Invalid lance", "danger")
            return redirect(url_for("campaigns.list_campaigns"))

    try:
        unit = campaign_service.update_campaign_unit(
            unit_id,
            condition=data.get("condition") or None,
            available=available,
            notes=data.get("notes") if "notes" in data else ...,
            is_omni=is_omni,
            lance_id=lance_id,
        )
    except ValueError as exc:
        flash(str(exc), "danger")
        if is_json:
            return jsonify({"success": False, "error": str(exc)}), 400
        if campaign_id:
            return redirect(url_for("campaigns.detail", id=int(campaign_id)))
        return redirect(url_for("campaigns.list_campaigns"))

    flash("Unit updated" if unit else "Unit not found", "success" if unit else "warning")
    if is_json:
        if unit:
            return jsonify({"success": True}), 200
        return jsonify({"success": False, "error": "Unit not found"}), 404
    target_id = unit.campaign_id if unit else campaign_id
    if not target_id:
        return redirect(url_for("campaigns.list_campaigns"))
    return redirect(url_for("campaigns.detail", id=int(target_id)))


@bp.route("/units/<int:unit_id>/delete", methods=["POST"])
def delete_unit(unit_id: int):
    data = request.get_json(silent=True) or request.form
    campaign_id = data.get("campaign_id")
    deleted = campaign_service.delete_campaign_unit(unit_id)
    flash("Unit removed" if deleted else "Unit not found", "info" if deleted else "warning")
    return _back_to(int(campaign_id) if campaign_id else None)


@bp.route("/<int:id>/pilots", methods=["POST"])
def add_pilot(id: int):  # noqa: A002
    try:
        campaign_service.add_campaign_pilot(
            id,
            request.form.get("name", ""),
            callsign=request.form.get("callsign"),
            gunnery=int(request.form.get("gunnery") or DEFAULT_PILOT_GUNNERY),
            piloting=int(request.form.get("piloting") or DEFAULT_PILOT_PILOTING),
            alpha_strike_skill=int(
                request.form.get("alpha_strike_skill") or campaign_service.GENERIC_AS_SKILL
            ),
            edge_tokens=int(request.form.get("edge_tokens") or 0),
            edge_abilities=request.form.get("edge_abilities"),
            improvement_sp=int(request.form.get("improvement_sp") or 0),
            wounds=int(request.form.get("wounds") or 0),
            status=request.form.get("status") or "alive",
            notes=request.form.get("notes"),
            preferred_unit_id=_optional_int(request.form.get("preferred_unit_id")),
        )
        flash("Pilot added", "success")
    except (TypeError, ValueError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else "Invalid pilot values", "danger")
    return redirect(url_for("campaigns.detail", id=id))


@bp.route("/<int:id>/sortie-history")
def sortie_history(id: int):  # noqa: A002
    campaign = campaign_service.get_campaign_by_id(id)
    if not campaign or campaign.ruleset != "aces":
        flash("Sortie History is only available for Aces campaigns", "danger")
        return redirect(url_for("campaigns.list_campaigns"))
    return render_template(
        "campaigns/sortie_history.html",
        campaign=campaign,
        sorties=aces_sortie_service.list_aces_sorties(id),
    )


@bp.route("/<int:id>/aces-pilots", methods=["POST"])
def add_aces_pilot(id: int):  # noqa: A002
    try:
        pilot = aces_pilot_service.create_aces_pilot(
            id,
            request.form.get("callsign", ""),
            request.form.get("pilot_type", ""),
            skill_sp=int(request.form.get("skill_sp") or 0),
            edge_sp=int(request.form.get("edge_sp") or 0),
            ability_sp=int(request.form.get("ability_sp") or 0),
            abilities=[a for a in request.form.getlist("abilities") if a],
            notes=request.form.get("notes"),
            hired=request.form.get("hired") == "on",
        )
        flash(f"Named Pilot {pilot.display_name} created", "success")
    except (TypeError, ValueError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else "Invalid pilot values", "danger")
    return redirect(url_for("campaigns.detail", id=id))


@bp.route("/pilots/<int:pilot_id>/history")
def pilot_history(pilot_id: int):
    history = aces_pilot_service.get_pilot_service_history(pilot_id)
    if not history:
        flash("Aces pilot not found", "danger")
        return redirect(url_for("campaigns.list_campaigns"))
    campaign = campaign_service.get_campaign_by_id(history["pilot"].campaign_id)
    return render_template("campaigns/pilot_history.html", campaign=campaign, **history)


@bp.route("/pilots/<int:pilot_id>/retire", methods=["POST"])
def retire_aces_pilot(pilot_id: int):
    try:
        pilot = aces_pilot_service.retire_aces_pilot(pilot_id)
    except ValueError as exc:
        flash(str(exc), "danger")
        campaign_id = request.form.get("campaign_id")
        if campaign_id:
            return redirect(url_for("campaigns.detail", id=int(campaign_id)))
        return redirect(url_for("campaigns.list_campaigns"))
    flash(f"{pilot.display_name} retired", "info")
    return redirect(url_for("campaigns.detail", id=pilot.campaign_id))


@bp.route("/pilots/<int:pilot_id>/recover-wound", methods=["POST"])
def recover_pilot_wound(pilot_id: int):
    campaign_id = request.form.get("campaign_id")
    try:
        pilot = campaign_service.recover_pilot_wound(pilot_id)
        flash(f"{pilot.name} recovered 1 wound ({pilot.wounds} remaining)", "success")
        target = pilot.campaign_id
    except ValueError as exc:
        flash(str(exc), "danger")
        target = int(campaign_id) if campaign_id else None
    if target:
        return redirect(url_for("campaigns.detail", id=int(target)))
    return redirect(url_for("campaigns.list_campaigns"))


@bp.route("/pilots/<int:pilot_id>/update", methods=["POST"])
def update_pilot(pilot_id: int):
    campaign_id = request.form.get("campaign_id")
    try:
        pilot = campaign_service.update_campaign_pilot(
            pilot_id,
            name=request.form.get("name"),
            callsign=request.form.get("callsign"),
            gunnery=_optional_int(request.form.get("gunnery")),
            piloting=_optional_int(request.form.get("piloting")),
            alpha_strike_skill=_optional_int(request.form.get("alpha_strike_skill")),
            edge_tokens=_optional_int(request.form.get("edge_tokens")),
            edge_abilities=request.form.get("edge_abilities"),
            improvement_sp=_optional_int(request.form.get("improvement_sp")),
            wounds=_optional_int(request.form.get("wounds")),
            status=request.form.get("status") or None,
            notes=request.form.get("notes"),
            preferred_unit_id=_optional_int(request.form.get("preferred_unit_id")),
        )
    except ValueError as exc:
        flash(str(exc), "danger")
        if campaign_id:
            return redirect(url_for("campaigns.detail", id=int(campaign_id)))
        return redirect(url_for("campaigns.list_campaigns"))
    flash("Pilot updated" if pilot else "Pilot not found", "success" if pilot else "warning")
    target = pilot.campaign_id if pilot else campaign_id
    if not target:
        return redirect(url_for("campaigns.list_campaigns"))
    return redirect(url_for("campaigns.detail", id=int(target)))


@bp.route("/pilots/<int:pilot_id>/delete", methods=["POST"])
def delete_pilot(pilot_id: int):
    campaign_id = request.form.get("campaign_id")
    try:
        deleted = campaign_service.delete_campaign_pilot(pilot_id)
    except ValueError as exc:
        flash(str(exc), "danger")
        if campaign_id:
            return redirect(url_for("campaigns.detail", id=int(campaign_id)))
        return redirect(url_for("campaigns.list_campaigns"))
    flash("Pilot removed" if deleted else "Pilot not found", "info" if deleted else "warning")
    if campaign_id:
        return redirect(url_for("campaigns.detail", id=int(campaign_id)))
    return redirect(url_for("campaigns.list_campaigns"))


@bp.route("/<int:id>/warchest", methods=["POST"])
def add_transaction(id: int):  # noqa: A002
    try:
        campaign_service.add_warchest_transaction(
            id,
            transaction_type=request.form.get("transaction_type") or "adjustment",
            description=request.form.get("description") or "",
            actual_amount=int(request.form.get("actual_amount") or 0),
            campaign_month=_optional_int(request.form.get("campaign_month")),
            gross_amount=_optional_int(request.form.get("gross_amount")),
            covered_amount=int(request.form.get("covered_amount") or 0),
            notes=request.form.get("notes"),
        )
        flash("Warchest transaction recorded", "success")
    except (TypeError, ValueError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else "Invalid transaction values", "danger")
    return redirect(url_for("campaigns.detail", id=id))


@bp.route("/<int:id>/travel", methods=["POST"])
def add_travel(id: int):  # noqa: A002
    try:
        campaign_service.create_travel_event(
            id,
            request.form.get("origin") or "",
            request.form.get("destination") or "",
            departure_campaign_month=_optional_int(request.form.get("departure_campaign_month")),
            jump_count=_optional_int(request.form.get("jump_count")),
            transport_mode=request.form.get("transport_mode") or "manual",
            standard_amount=_optional_int(request.form.get("standard_amount")),
            employer_payment=_optional_int(request.form.get("employer_payment")),
            actual_expense=_optional_int(request.form.get("actual_expense")),
            gross_cost=_optional_int(request.form.get("gross_cost")),
            covered_amount=_optional_int(request.form.get("covered_amount")),
            actual_warchest_impact=_optional_int(request.form.get("actual_warchest_impact")),
            notes=request.form.get("notes"),
            contract_id=_optional_int(request.form.get("contract_id")),
        )
        flash("Travel started", "success")
    except (TypeError, ValueError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else "Invalid travel values", "danger")
    return redirect(url_for("campaigns.detail", id=id))


@bp.route("/travel/<int:event_id>/complete", methods=["POST"])
def complete_travel(event_id: int):
    campaign_id = request.form.get("campaign_id")
    try:
        arrival = _optional_int(request.form.get("arrival_campaign_month"))
    except (TypeError, ValueError):
        flash("Invalid arrival month", "danger")
        return redirect(url_for("campaigns.list_campaigns"))
    event = campaign_service.complete_travel_event(event_id, arrival_campaign_month=arrival)
    if event:
        flash("Travel completed", "success")
    else:
        flash("Travel event not found", "warning")
    target = event.campaign_id if event else campaign_id
    if target:
        return redirect(url_for("campaigns.detail", id=int(target)))
    return redirect(url_for("campaigns.list_campaigns"))


@bp.route("/units/<int:unit_id>/truly-destroyed", methods=["POST"])
def mark_truly_destroyed(unit_id: int):
    campaign_id = request.form.get("campaign_id")
    try:
        unit = after_action_service.mark_unit_truly_destroyed(unit_id)
        flash(f"{unit.chassis} marked truly destroyed", "info")
        target = unit.campaign_id
    except ValueError as exc:
        flash(str(exc), "danger")
        target = int(campaign_id) if campaign_id else None
    if target:
        return redirect(url_for("campaigns.detail", id=int(target)))
    return redirect(url_for("campaigns.list_campaigns"))


@bp.route("/<int:id>/units/<int:unit_id>/sell", methods=["POST"])
def sell_unit(id: int, unit_id: int):  # noqa: A002
    try:
        unit = campaign_service.sell_campaign_unit(id, unit_id)
        flash(f"Sold {unit.chassis}. {unit.notes}", "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    return _back_to(id)


@bp.route("/units/<int:unit_id>/omni", methods=["POST"])
def reconfigure_omni(unit_id: int):
    campaign_id = request.form.get("campaign_id")
    owner = campaign_service.get_campaign_by_id(int(campaign_id)) if campaign_id else None
    if owner and owner.ruleset == "aces":
        flash("Aces Omni configuration changes are made while preparing a Sortie", "danger")
        return redirect(url_for("campaigns.detail", id=owner.id))
    try:
        cost = int(request.form.get("cost") or 0)
        mul_unit_id = mul_service.parse_unit_id(request.form.get("mul_unit_id"))
        unit = after_action_service.reconfigure_omni_from_search(unit_id, mul_unit_id, cost=cost)
        flash(f"{unit.chassis} reconfigured to {unit.variant}", "success")
        target = unit.campaign_id
    except (TypeError, ValueError, RuntimeError) as exc:
        message = "Invalid Omni configuration" if isinstance(exc, TypeError) else str(exc)
        flash(message, "danger")
        target = int(campaign_id) if campaign_id else None
    if target:
        return redirect(url_for("campaigns.detail", id=int(target)))
    return redirect(url_for("campaigns.list_campaigns"))


@bp.route("/repairs/<int:order_id>/update", methods=["POST"])
def update_repair(order_id: int):
    campaign_id = request.form.get("campaign_id")
    try:
        order = after_action_service.update_repair_order(
            order_id,
            gross_cost=int(request.form.get("gross_cost") or 0),
            notes=request.form.get("notes"),
        )
        flash("Repair Order updated", "success")
        target = order.campaign_id
    except (TypeError, ValueError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else "Invalid repair cost", "danger")
        target = int(campaign_id) if campaign_id else None
    if target:
        return redirect(url_for("campaigns.detail", id=int(target)))
    return redirect(url_for("campaigns.list_campaigns"))


@bp.route("/repairs/<int:order_id>/complete", methods=["POST"])
def complete_repair(order_id: int):
    campaign_id = request.form.get("campaign_id")
    try:
        after_action_service.update_repair_order(
            order_id,
            gross_cost=int(request.form.get("gross_cost") or 0),
            notes=request.form.get("notes"),
        )
        order = after_action_service.complete_repair_order(order_id)
        flash("Repair completed", "success")
        target = order.campaign_id
    except (TypeError, ValueError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else "Invalid repair", "danger")
        target = int(campaign_id) if campaign_id else None
    if target:
        return redirect(url_for("campaigns.detail", id=int(target)))
    return redirect(url_for("campaigns.list_campaigns"))


@bp.route("/repairs/<int:order_id>/cancel", methods=["POST"])
def cancel_repair(order_id: int):
    campaign_id = request.form.get("campaign_id")
    try:
        order = after_action_service.cancel_repair_order(order_id)
        flash("Repair Order cancelled", "info")
        target = order.campaign_id
    except ValueError as exc:
        flash(str(exc), "danger")
        target = int(campaign_id) if campaign_id else None
    if target:
        return redirect(url_for("campaigns.detail", id=int(target)))
    return redirect(url_for("campaigns.list_campaigns"))


@bp.route("/<int:id>/advance-month")
def advance_month_form(id: int):  # noqa: A002
    campaign = campaign_service.get_campaign_by_id(id)
    if not campaign:
        flash("Campaign not found", "danger")
        return redirect(url_for("campaigns.list_campaigns"))
    if campaign.ruleset == "aces":
        flash("Aces campaigns have no monthly pay or maintenance cycle", "info")
        return redirect(url_for("campaigns.detail", id=id))
    try:
        preview = after_action_service.preview_month_advance(id)
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("campaigns.detail", id=id))
    return render_template(
        "campaigns/advance_month.html",
        campaign=campaign,
        preview=preview,
        active_contract=contract_service.get_active_contract(id),
        month_label=campaign_service.campaign_month_label(campaign),
    )


@bp.route("/<int:id>/advance-month", methods=["POST"])
def advance_month(id: int):  # noqa: A002
    owner = campaign_service.get_campaign_by_id(id)
    if owner and owner.ruleset == "aces":
        flash("Aces campaigns have no monthly pay or maintenance cycle", "info")
        return redirect(url_for("campaigns.detail", id=id))
    try:
        campaign = after_action_service.advance_campaign_month(
            id,
            base_pay=int(request.form.get("base_pay") or 0),
            maintenance=int(request.form.get("maintenance") or 0),
        )
        flash(f"Advanced to {campaign_service.campaign_month_label(campaign)}", "success")
        return redirect(url_for("campaigns.detail", id=campaign.id))
    except (TypeError, ValueError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else "Invalid month-advance values", "danger")
        return redirect(url_for("campaigns.advance_month_form", id=id))


@bp.route("/<int:id>/sorties", methods=["POST"])
def create_aces_sortie(id: int):  # noqa: A002
    try:
        sortie = campaign_service.create_aces_sortie(
            id,
            request.form.get("name") or "",
            scenario_pv=_optional_int(request.form.get("scenario_pv")),
            scenario_type=request.form.get("scenario_type"),
            location=request.form.get("location"),
            notes=request.form.get("notes"),
        )
        flash("Sortie created", "success")
        return redirect(url_for("contracts.sortie_detail", id=sortie.id))
    except (TypeError, ValueError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else "Invalid Sortie values", "danger")
        return redirect(url_for("campaigns.detail", id=id))


@bp.route("/<int:id>/mul-search")
def mul_search(id: int):  # noqa: A002
    campaign = campaign_service.get_campaign_by_id(id)
    if not campaign:
        return jsonify({"success": False, "error": "Campaign not found"}), 404
    if campaign.mul_faction_id is None or campaign.mul_era_id is None:
        return (
            jsonify({"success": False, "error": "Campaign has no MUL faction/era configured"}),
            400,
        )
    query = (request.args.get("q") or "").strip()
    if not query:
        return jsonify({"success": True, "data": {"results": []}})
    try:
        results = mul_service.search_variants(
            query,
            faction_id=campaign.mul_faction_id,
            era_id=campaign.mul_era_id,
        )
    except (ValueError, RuntimeError) as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    return jsonify({"success": True, "data": {"results": results}})


@bp.route("/<int:id>/purchase-unit", methods=["POST"])
def purchase_unit(id: int):  # noqa: A002
    try:
        unit = campaign_service.purchase_campaign_unit(
            id,
            mul_service.parse_unit_id(request.form.get("mul_unit_id")),
            search_name=request.form.get("search_name") or "",
            unit_type_id=_optional_int(request.form.get("unit_type_id")),
            campaign_lance_id=_optional_int(request.form.get("campaign_lance_id")),
        )
        flash(f"Purchased {unit.display_name} for the Player Force", "success")
    except (TypeError, ValueError, RuntimeError) as exc:
        message = "Invalid purchase values" if isinstance(exc, TypeError) else str(exc)
        flash(message, "danger")
    return redirect(url_for("campaigns.detail", id=id))


@bp.route("/units/<int:unit_id>/retire", methods=["POST"])
def retire_unit(unit_id: int):
    campaign_id = request.form.get("campaign_id")
    try:
        unit = after_action_service.retire_campaign_unit(unit_id)
        flash(f"{unit.chassis} retired from service", "info")
        target = unit.campaign_id
    except ValueError as exc:
        flash(str(exc), "danger")
        target = int(campaign_id) if campaign_id else None
    return _back_to(target)
