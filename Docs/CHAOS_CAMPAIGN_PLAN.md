# Chaos Campaign Build-Out Plan

Source rules: `docs/hot_spots_draconis_reach.pdf`, pp. 13-40 (Chaos Campaign: Mercenaries).
Goal: turn the Chaos side from a manual ledger into a rules-driven campaign, **without changing Aces behaviour**.

## 0. Ground rules (apply to every phase)

**Aces safety**
- New Chaos rules go in `app/services/chaos_rules.py` (pure functions and tables, no DB) and `app/services/chaos_*_service.py` (DB work). Do not edit `aces_*` modules.
- `campaign_rules.py` stays the single dispatch point. Where an existing shared function must change (e.g. `repair_cost`), add the Chaos behaviour inside the non-`aces` branch only.
- Shared tables (`Campaign`, `CampaignPilot`, `Contract`, `Sortie`, `WarchestTransaction`) get **additive columns with defaults** only, via the `extra_columns` dict in `app/extensions.py` (same mechanism as `ruleset`). No NOT NULL columns without defaults, no table rebuilds.
- Every new service entry point starts with `campaign_rules.require_ruleset(campaign, "chaos")`.
- Every phase adds at least one test asserting an Aces campaign is unaffected. Run `uv run pytest -q` (all `test_aces_*` must stay green) and `uv run ruff check .` before each phase is considered done.
- New models need adding to `app/models/__init__.py` and to `campaign_file_service.py` (export/import), with a `test_campaign_file.py` round-trip case. Old files without the new fields must still import (default values).

**Conventions** (per `docs/ARCHITECTURE.md`): `session_scope()`, `expunge()` before returning, thin blueprints, dual JSON/form routes, `int()` validation at route level, flash before `is_json`. Money always posts through `_post_wp` so it lands in `WarchestTransaction`.

**Behaviour principle:** compute and prefill, but keep every computed amount overridable. Players run this beside a tabletop game and will disagree with the app sometimes. Store the computed value and the override so history stays explainable.

## Phase overview

| Phase | Suggestions | Delivers | Depends on |
|---|---|---|---|
| 1 | #1 Contract steps, #2 Monthly money | Rules-driven contracts and monthly cash flow | none |
| 2 | #3 Combat Pay, #4 Reputation | Per-track payout and Reputation events | Phase 1 |
| 3 | #5 Warchest Debt | Debt, interest on Reputation, track skip | Phases 1-2 |
| 4 | #6 Chaos pilots, #7 Handicap/BSP | Named Pilot progression and track-force balancing | Phase 2 |
| 5 | #8 Salvage/ransom, #9 Repair corrections | Remaining economy | Phase 1 (#8), none (#9) |
| 6 | #10 Setup options, Scale rules | Starting options and Scale enforcement | Phases 1-4 |

Phases are independently shippable. #9 has no dependencies and is a good warm-up.

---

## Phase 1 - Contract terms and monthly money

### #1 Contract Steps table and negotiation (rules p. 27-28)

**Data** - `chaos_rules.py`:
- `CONTRACT_STEPS`: 17 rows (step -> base pay %, command rights, salvage rights, support term, transport %), with `None` for the em-dash cells. Source: Contract Steps Table, p. 28.
- Helpers: `step_for_value(term, value)`, `nearest_valid_step(term, step, direction)` (em-dash handling: you must move to the next marked step).
- `negotiate(defaults, reputation_spent, swaps) -> NegotiatedTerms` or raises `ValueError`:
  - Reputation steps <= `campaign.reputation` and <= `2 x scale`.
  - No term raised more than `scale` steps in total (Reputation + swaps).
  - A swap = drop 2 steps in one term to raise another by 1; at most 2 swaps.
  - Em-dash steps cannot be landed on; the move must reach the next marked step.

**Model** - additive columns on `Contract`:
- `base_pay_step`, `command_step`, `salvage_step`, `support_step`, `transport_step` (INTEGER, nullable).
- `support_kind` (`straight`/`battle`) plus `battle_percent` (INTEGER default 0); the current `support_percent` stays as the Straight % so existing repair coverage keeps working.
- Keep `salvage_rights`/`command_rights` text columns, now written from the step (e.g. `"70%"`, `"Liaison"`), so old contracts and exports remain valid. Add numeric `salvage_percent` (INTEGER, `-1` meaning Exchange) and `command_level` (`independent|liaison|house|integrated`).
- Existing contracts: leave step columns NULL and treat as "custom terms" (manual mode still works).

**Service** - `chaos_contract_service.negotiate_contract(campaign_id, offered_steps, rep_allocation, swaps)` creates or updates the draft contract through `contract_service.create_contract/update_contract`. Does not replace them.

**UI** - `templates/contracts/` negotiation panel: five term rows with step buttons, live "Reputation used / available" and "swaps used" counters, validation messages inline. A "Custom terms" toggle preserves today's free-entry behaviour.

**Also** - the Simple Contract preset (100% pay, 100% transport, Independent, Straight/100, 50% salvage; p. 25) as one button.

**Tests** - table lookups, em-dash behaviour, each cap, the p. 28 worked example (Base Pay 4->5->6 via Reputation plus Liaison sacrifice), Aces contract-free flow unaffected.

### #2 Automatic monthly Base Pay and maintenance (p. 26)

**Rules** - `chaos_rules.py`:
- `monthly_maintenance(scale) = 500 * scale`, using the active contract's Scale, else the last completed or cancelled contract's Scale, else `campaign.scale`.
- `monthly_base_pay(scale, base_pay_percent) = round_half_up(500 * scale * pct / 100)`, zero with no active contract.
- `travel_month_coverage(contract, travel_events)`: transport % applied to base pay for travel months, capped at one-third of contract length (round down, min 0).

**Service** - extend `preview_month_advance` (return `suggested_base_pay`, `suggested_maintenance`, and a breakdown list) and have `advance_campaign_month` accept `base_pay=None, maintenance=None`. `None` means use the computed value; explicit numbers (including 0) override. Existing callers and tests that pass numbers keep working.

**Contract month tracking** - add `Contract` completion nudge: when `contract_month > length_months`, the preview warns that the contract has ended and offers "Complete contract" and the maintenance-only continuation.

**UI** - `advance_month.html`: prefill the two inputs with computed values, show the breakdown ("500 x Scale 2 = 1,000; Base Pay 90% = 900"), keep fields editable. Remove the "not recalculated" note.

**Tests** - Scale 1/2/3 maintenance; no-contract month uses last Scale; 90% base pay rounding; travel-month coverage cap; override still posts exactly what was typed; Aces has no month advance (unchanged).

---

## Phase 2 - Combat Pay and Reputation

### #3 Combat Pay calculator (p. 26)

**Rules** - `chaos_rules.combat_pay(track_scale, *, broke_contract, any_objective, any_crippled_or_destroyed, vp_player, vp_opponent, all_objectives, single_objective=False, opponent_objectives=0)` returning `(tier, amount)`:
- Broke contract -> 0. No objectives and nothing crippled/destroyed -> 0.
- Unsuccessful (not broken) -> `ceil(500 * scale / 2)`.
- Successful (`vp_player > vp_opponent` and at least one objective) -> `500 * scale`.
- All objectives (or the single-objective rule: completed and opponent completed none) -> `750 * scale`.
- Only the highest tier applies, never cumulative. Success additionally requires at least one completed objective (p. 29).

**Model** - additive on `Sortie`: `objective_vp`, `opponent_vp`, `objectives_all_completed` (BOOLEAN), `combat_pay_tier` (VARCHAR), `pilot_sp_pool` (INTEGER default 0). Existing `combat_pay` stays the posted amount.

**Service** - extend `apply_after_action` with optional `objective_vp/opponent_vp/all_objectives`. If `combat_pay` is not supplied, compute it; if supplied, treat as an override and record the tier as `"manual"`. Add `preview_combat_pay(...)` for the form. The track Scale is `Sortie.scale`, which already exists.

**UI** - After Action form (`sorties/detail.html`, the Chaos branch only): objective VP inputs, "All objectives completed", live pay preview with tier label, override checkbox.

**Tests** - each tier, the highest-only rule, the p. 37 example (750 SP at Scale 1 all-objectives), override path, existing `test_after_action` behaviour unchanged.

### #4 Reputation events (p. 25, 38)

**Model** - new `ReputationEvent` (campaign_id, campaign_month, delta, reason, related_entity_type/id, resulting_reputation, created_at). One file in `app/models/`, same style as `WarchestTransaction`. `Campaign.reputation` stays as the cached current value.

**Service** - `chaos_reputation_service.py`:
- `post_reputation(session, campaign, delta, reason, ...)` - single writer, mirrors `_post_wp`.
- `on_contract_completed(contract, victorious)` -> +1.
- `on_contract_broken(campaign, contract, escape_clause)` -> `-3`, or `-1` if the remaining roster PV < 2/3 of the Scale limit; "half the Reputation, min -3" per p. 25. (Resolve the wording ambiguity: p. 25 says half, minimum -3; p. 38 says normally -3. Implement `-max(3, ceil(rep/2))` as an option behind one named constant and document the choice.)
- `piracy_roll(session, campaign, earned_sp, victorious, roll)`: 2D6 target 9+ (-2 if victorious); failure -> `-ceil(earned_sp / 500)`. Roll supplied by the player (or rolled server-side with a "roll for me" button).
- `building_penalty(...)` and generic `manual_adjustment(...)` for contract-specific crimes.
- Debt penalties are added in Phase 3.

**Integration** - `complete_contract` and `cancel_contract` (the latter replaces the raw `reputation_delta` with the break-contract rule while still accepting a manual extra delta). Victory definition for completion is a checkbox on the complete form ("contract victorious") because the rules leave it to the Mission Briefing.

**UI** - Reputation history card on the campaign page; the manual edit field on the campaign form stays but now logs a `manual_adjustment` event when changed.

**Tests** - completion +1, break penalties and escape clause, piracy table, event/balance consistency, manual edit logged, Aces: no events created.

---

## Phase 3 - Warchest Debt (p. 36-37)

**Model** - additive on `Campaign`: `debt_balance` (INTEGER default 0), `debt_since_month` (INTEGER null), `debt_track_skipped` (BOOLEAN default 0). Debt is a **separate account** from `warchest_balance` per p. 36.

**Rules** - `chaos_rules.py`:
- `can_spend_on(kind)` - only `maintenance` and `transportation` may go into debt; purchases, training, pilot hires, Omni reconfiguration are blocked while `debt_balance > 0`.
- `debt_repayment(income) = ceil(income / 2)` minimum (at least half of any SP gained before pilot allocation).
- `debt_months(campaign, current_month)`; Reputation penalty `-1 per full six months`, cumulative (6 mo = -1, 12 mo = -2, 18 mo = -3...), posted once per threshold through `ReputationEvent`.

**Service** - `chaos_debt_service.py`:
- Hook into `_post_wp` callers for maintenance and transport: if the warchest cannot cover it, move the shortfall to `debt_balance` instead of going negative.
- `apply_income(session, campaign, amount)` called by combat pay, base pay and salvage posting to divert the repayment share.
- `evaluate_debt(campaign)` at month advance: posts the six-month Reputation penalty and surfaces the three exits.
- Exits: `sell_assets` (reuses `sell_campaign_unit` - check it is not Aces-only; it currently requires the Aces ruleset, so add a Chaos sale at PV x 20, halved if not fully repaired), `retire_campaign` (sets status), `skip_track` (once per debt period; sets `debt_track_skipped`, restricts activity to repairs, drops Command Rights one level for the next track).

**Guardrails** - Skip-track and "repairs only" enforcement lives in the service (reject purchase/train calls with a clear message), not only in the UI.

**UI** - warchest banner showing debt, months in debt, and the exit options. Advance-month preview shows the repayment split.

**Tests** - shortfall goes to debt, purchases blocked, half-repayment on income, 6/12/18-month penalties, skip-track once, sale halved when unrepaired, Aces warchest never goes to debt (unchanged behaviour).

---

## Phase 4 - Named Pilots and track balancing

### #6 Chaos Named Pilot progression (p. 17, 34-35)

**Rules** - new `chaos_pilot_rules.py` (do **not** reuse or edit `aces_pilot_rules.py`; the caps and costs differ):
- Improvement table with handicap: Gunnery 3/2/1/0 at 300/700/1200/2200 (H 12/28/48/88); Piloting 4/3/2/1/0 at 100/200/700/1200/... ; AS Skill 3/2/1/0 at 400/900/1900/3400 (H 16/36/76/136); Edge tokens 2-10 at 60/120/200/300/420/560/720/900/1100 (H 2/5/8/12/17/22/29/36/44); Edge abilities 1-5 at 60/180/360/600/900 (H 2/8/14/24/36). **Verify every value against p. 34 before coding** - the PDF text extraction of that table is garbled and the start-of-campaign table on p. 17 differs slightly (e.g. skill 4->3 at 300).
- Constants: `MAX_NAMED_PILOTS = 4`, `NEW_NAMED_PILOT_COST = 150`, `HEAL_COST_PER_WOUND = 30`, `STARTING_PILOT_SP = 150`, `MVP_BONUS_SP = 20`, `PILOT_SP_CAP_PER_TRACK = 100`, `PILOT_POOL_CAP_PER_SCALE = 200`.
- `derive_state(skill_sp, edge_sp, ability_sp)` and `handicap(state)`.
- Battle armor named pilots: half cost (round down), half SP gained, handicap halved (round up) when averaged.

**Model** - reuse the existing `CampaignPilot` columns (`skill_sp`, `edge_sp`, `ability_sp`, `total_sp_earned`, `mvp_count`) and `PilotAdvancementEvent`. Add `is_named` (BOOLEAN default 1 for Chaos, since today every Chaos pilot is effectively named) only if non-named MechWarriors need representing (see Open Questions).

**Service** - `chaos_pilot_service.py`: `allocate_track_sp(sortie_id, pool, allocations, mvp_pilot_id)` - validates the pool against `200 x Scale` and `100/pilot`, splits evenly across participating named pilots (including ones killed in the track), adds the 20 SP MVP bonus outside the pool, requires full allocation of each share across the three columns, and writes `PilotAdvancementEvent`s. `hire_named_pilot`, `heal_pilot` (30 SP/wound, 2 wounds per month, 1 per track gap).

**Integration** - the After Action form's "SP to named pilots" field feeds `pilot_sp_pool`; combat pay minus the pool goes to the Warchest.

**UI** - Chaos pilot card with the three progress columns and a handicap badge; allocation modal after After Action.

**Tests** - each threshold crossing, caps, dead-pilot share, MVP bonus, p. 34 Kirby example (60/60 split, handicap 7), four-pilot cap, heal limits; Aces pilot tests untouched.

### #7 Track force handicap and BSP (p. 29-30, 35)

**Rules** - `chaos_rules.py`: `average_handicap(pilots)` (round up, BA halved, unassigned pilots count as 0 when the 500 BV/PV option is on), `handicap_bsp(mine, theirs)`, `scale_bsp_allotment(scale)` = `5 * scale` for Alpha Strike, `unused_pv_bsp(pv_limit, pv_used, scale)` = `min(floor(unused / 3), 5 * scale)`.

**Model** - additive on `Sortie`: `opponent_avg_handicap` (INTEGER null), `bsp_total` (INTEGER null, informational).

**Service** - `chaos_sortie_service.compute_bsp(sortie_id, opponent_avg_handicap)` returns the breakdown. Informational only - BSP is spent at the table, not tracked in the Warchest.

**UI** - Sortie planning panel: "Your avg handicap X | opponent Y | BSP: base 5, unused PV +N, handicap +M = total". Opponent handicap is typed in.

**Tests** - rounding, BA halving, cap, equal handicaps give 0. Aces sorties show no panel.

---

## Phase 5 - Salvage and repairs

### #8 Salvage and ransom (p. 26, 31-32)

**Rules** - `chaos_rules.py`: `salvage_value(pv) = pv * 20`; `salvage_payout(value, rights)`: percentage rights -> `round_half_up(value * pct / 100)`, Exchange -> `floor(value / 4)` with no purchase; `buy_salvaged_unit_cost(value, rights)` = the salvage value minus the share already received (matches the p. 37 example: 413 value, 289 paid, 124 to keep).

**Model** - new `SalvageEntry` (sortie_id, mul/unit snapshot fields, pv, value, payout, status `offered|sold|kept|lost_to_opponent|ransomed`). Salvage of the player's own lost units to opponents is logged with `direction="lost"` so ransom can be offered at contract end.

**Service** - `chaos_salvage_service.py`: `add_salvage(sortie_id, units)`, `keep_unit(entry_id)` (creates a `CampaignUnit` in destroyed/crippled condition, pays the balance), `sell_entry(entry_id)`, `offer_ransom(contract_id)`, `buy_back(entry_id)` (price = salvage value; salvage rights do not apply; skip entirely for piracy contracts). Truly destroyed units cannot be salvaged. Post as `salvage` transactions through `_post_wp`.

**Integration** - `apply_after_action`'s manual `salvage_wp` remains as a fallback ("manual SP") and is summed with computed entries.

**UI** - Salvage card on After Action with MUL unit search (reuse the existing MUL lookup used for purchases), per-entry Keep/Sell, and a ransom list on contract completion.

**Tests** - percentage and Exchange payouts, p. 37 example, keep cost, ransom cost, piracy exclusion, truly-destroyed exclusion.

### #9 Repair and between-track corrections (p. 31-33)

**Rules** - inside the Chaos branch of `campaign_rules.repair_cost` (signature gains optional `tech_base` and `unit_category`; Aces path untouched):
- Clan or Mixed tech: x1.5, round up.
- Combat vehicles and battle armor: halve, round up. Order: apply the tech multiplier then halve, per the table footnote (confirm with the rules; add a test documenting the choice).
- Battle armor: troopers lost -> structure level; more than half lost -> crippled; all lost -> destroyed. Healing a trooper 10 SP, replacing one 20 SP.

**Service** -
- Armour/non-crippling Omni repairs do not make the unit unavailable next track; other repairs mark the unit unavailable for the next track in the same month (`CampaignUnit.available` is already used; add a `repair_month` marker only if needed).
- Healing cap in `chaos_pilot_service.heal_pilot` (Phase 4) - until then, add the cap to `recover_pilot_wound`'s Chaos path.
- Sale of a unit with open repairs: value halved (round down), used by the Phase 3 sell-assets exit.

**Data source** - tech base and unit category come from the MUL snapshot already stored on `CampaignUnit` (`mul_snapshot_json`); fall back to "Inner Sphere" when missing and expose an edit field.

**Tests** - table-driven repair costs for each tier x tech base x category, rounding, armour-only Omni exemption. Run `test_aces_*` repair tests to confirm Aces costs are unchanged.

---

## Phase 6 - Setup options and Scale rules

### #10 Company options, starting forces and Scale (p. 15-20, 36, 38)

- **Starting force wizard** (new campaign flow, Chaos only): choose a background or Veteran Command; enforce 100 PV and 1-3 units at start (Alpha Strike), Warchest 3,000 SP, Reputation 1, two Named Pilots with 150 SP each, Scale 1. Veteran Command: 9 units max, 4 pilots, 4,000 SP across them (500-2,000 each), Warchest 6,000, Reputation 5. Reuse the existing Force -> Campaign graduation and validate the chosen force against these limits rather than building a new unit picker.
- **Company options** stored as `Campaign.company_options` (JSON text, additive column): `battle_armor`, `tanker`, `mech_commander` (110 PV and +110 per Scale, no free BSP). Options feed #7's BSP calculation.
- **Regular Military**: `Campaign.command_type` (`mercenary|regular`), fixed simple-contract terms, rank table from Reputation. Include only if the user plays regular commands (see Open Questions).
- **Scale change**: `campaign.scale` changes only when a new contract is drafted; track Scale (`Sortie.scale`) validated as `<= min(contract.scale)`; the contract roster enforcement already exists in `_validate_contract_roster_limits` and stays.
- **Campaign end**: warning when the calendar passes the Draconis Reach window (April 3151 - June 3152, 15 months) via `starting_bt_year/month` and `current_campaign_month`.

**Tests** - starting-force validation for each option, Scale gating, Aces creation path unchanged (`create_aces_campaign` is separate and must not be touched).

---

## Cross-cutting work

- **Docs** - update `docs/ARCHITECTURE.md` (new models and services, Chaos rule module), `docs/TESTING.md` only if new fixtures are added. While there, reconcile the Aces "crippled" multiplier (docs say 50, `ACES_REPAIR_MULTIPLIERS` says 60) after checking the Aces rules - docs fix only, no code change unless the code is wrong.
- **Export/import** - every new column/model above is added to `campaign_file_service.py` with tolerant defaults on import.
- **Fixtures** - add a `chaos_campaign` fixture to `tests/conftest.py` (Chaos campaign with a contract, two pilots, two units) so Chaos tests do not each rebuild it.
- **Regression gate per phase** - `uv run pytest -q`, `uv run ruff check .`, and a manual Aces smoke test (create Aces campaign -> Sortie -> After-Sortie -> Between Sorties).

## Open questions (answer before the phase that needs them)

1. **Phase 2 (#4):** Break-contract Reputation - "half, min -3" (p. 25) or flat -3 (p. 38)? Plan defaults to `-max(3, ceil(rep/2))`.
2. **Phase 4 (#6):** Do you track non-named MechWarriors/crews (100 SP to hire), or is every Chaos pilot a Named Pilot? This decides whether `is_named` is needed.
3. **Phase 4 (#7):** Is the opponent typically a person at your table (type in their handicap) or do you want an opponent force record?
4. **Phase 6 (#10):** Do you want Regular Military commands and the parent-command purchase tables (p. 19-24), or mercenary only?
5. **All phases:** BattleTech (BV) rules or Alpha Strike (PV) only? The app is PV-only today, so the plan assumes Alpha Strike throughout (SP formulas that differ by system, e.g. rearm 20 vs 10 per ton, use the Alpha Strike values).
6. **#9:** Repair cost halving and the Clan multiplier order, and the exact p. 34 table values, should be confirmed against the physical book since the PDF text for those tables is garbled.

## Suggested order of work

1. #9 (no dependencies; low risk warm-up)
2. #1 -> #2 (Phase 1)
3. #3 -> #4 (Phase 2)
4. #5 (Phase 3)
5. #6 -> #7 (Phase 4)
6. #8 (Phase 5)
7. #10 (Phase 6)
