"""Strictly read-only planners for inventory_item_op & world_object_interact (v0.3.0).

Covers the #1 and #2 highest-frequency OSRS primitives (56.0% of Max Cape actions):
- `plan_inventory_op`: drop, drop_all (with keep filter & column-ordered batch_slots),
  eat, drink, equip, use, use_on, open, bury, find + side-tab switch check.
- `plan_object_interact`: interrupt/full/busy checks + viewport-prioritized nearest object
  selection with hull aim_points and SSE wait predicates.
"""

from __future__ import annotations

from typing import Any

from .models import compute_inventory_meta

VALID_INV_OPS: frozenset[str] = frozenset(
    {"drop", "drop_all", "eat", "drink", "equip", "use", "use_on", "use_on_batch", "open", "bury", "find"}
)

_OP_VERB_PREFS: dict[str, tuple[str, ...]] = {
    "drop": ("drop",),
    "drop_all": ("drop",),
    "eat": ("eat",),
    "drink": ("drink",),
    "equip": ("wield", "wear", "equip"),
    "use": ("use",),
    "use_on": ("use",),
    "use_on_batch": ("use",),
    "open": ("open", "empty"),
    "bury": ("bury",),
    "find": (),
}

_OP_DEFAULT_VERB: dict[str, str] = {
    "drop": "Drop",
    "drop_all": "Drop",
    "eat": "Eat",
    "drink": "Drink",
    "equip": "Equip",
    "use": "Use",
    "use_on": "Use",
    "use_on_batch": "Use",
    "open": "Open",
    "bury": "Bury",
    "find": "Examine",
}


def _slot_actions(entry: dict[str, Any]) -> list[str]:
    raw = entry.get("actions")
    if not isinstance(raw, list):
        return []
    return [str(a).strip() for a in raw if isinstance(a, str) and a.strip() and a.strip().lower() != "null"]


def _slot_box(entry: dict[str, Any]) -> list[int] | None:
    raw = entry.get("slot_box") if entry.get("slot_box") is not None else entry.get("box")
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            return [int(raw[0]), int(raw[1]), int(raw[2]), int(raw[3])]
        except (TypeError, ValueError):
            return None
    return None


def _matches_substr(entry: dict[str, Any], needle_low: str) -> bool:
    name = str(entry.get("name") or "").lower()
    if needle_low in name:
        return True
    if needle_low.isdigit() and str(entry.get("id", "")) == needle_low:
        return True
    return False


def _find_preferred_verb(entry: dict[str, Any], preferred_lows: tuple[str, ...]) -> str | None:
    actions = _slot_actions(entry)
    for pref in preferred_lows:
        for act in actions:
            if act.lower() == pref or pref in act.lower():
                return act
    return None


def _matches_slot(entry: dict[str, Any], *, item_low: str | None, preferred_lows: tuple[str, ...]) -> tuple[bool, str | None]:
    if not isinstance(entry, dict) or int(entry.get("id", 0) or 0) <= 0:
        return False, None
    actions = _slot_actions(entry)
    matched_verb = _find_preferred_verb(entry, preferred_lows) if preferred_lows else None

    if item_low is not None:
        if not _matches_substr(entry, item_low):
            return False, None
        # If item name matched and actions exist, prefer verb match (but still allow when actions missing/legacy)
        if preferred_lows and actions and matched_verb is None and preferred_lows not in (("drop",), ("use",)):
            return False, None
        return True, matched_verb

    # No item substring provided: require an explicit action verb match (for eat/drink/equip/bury/open)
    if preferred_lows:
        if matched_verb is not None:
            return True, matched_verb
        return False, None
    return True, None


def _not_found(op: str) -> dict[str, Any]:
    return {
        "status": "not_found",
        "op": op,
        "slot": None,
        "item_id": None,
        "item_name": None,
        "qty": 0,
        "action_verb": None,
        "shift_click": False,
        "slot_box": None,
        "recommended_wait": [],
    }


def plan_inventory_op(
    inv_state: dict[str, Any],
    *,
    op: str,
    item: str | None = None,
    target_item: str | None = None,
    keep: list[str] | None = None,
) -> dict[str, Any]:
    """Plan the next strictly read-only inventory slot interaction."""
    op_norm = str(op).strip().lower()
    if op_norm not in VALID_INV_OPS:
        raise ValueError(f"Unsupported inventory op {op!r}; expected one of {sorted(VALID_INV_OPS)}")

    inventory = [it for it in (inv_state.get("inventory") or []) if isinstance(it, dict)]
    active_tab = inv_state.get("active_tab")
    tabs = inv_state.get("tabs") if isinstance(inv_state.get("tabs"), dict) else {}

    # Require Inventory side-tab (index 3) to be active before clicking slots (except pure read-only `find`)
    if op_norm != "find" and active_tab is not None and int(active_tab) != 3 and tabs.get("inventory"):
        return {
            "status": "switch_tab",
            "op": op_norm,
            "key": "Escape",
            "tab_box": list(tabs["inventory"]),
            "active_tab": int(active_tab),
            "slot": None,
            "item_id": None,
            "item_name": None,
            "qty": 0,
            "action_verb": None,
            "shift_click": False,
            "slot_box": None,
            "recommended_wait": ["tick=+1"],
        }

    item_low = item.strip().lower() if (item is not None and item.strip()) else None
    keep_lows = [str(k).strip().lower() for k in (keep or []) if str(k).strip()]
    preferred_lows = _OP_VERB_PREFS[op_norm]

    def _is_kept(entry: dict[str, Any]) -> bool:
        return any(_matches_substr(entry, kl) for kl in keep_lows)

    shift_drop_setting = inv_state.get("shift_drop_enabled")
    shift_drop_allowed = True if shift_drop_setting is None else bool(shift_drop_setting)

    # 1. Batch drop_all (shift-click all matching non-kept slots in column-wise OSRS order)
    if op_norm == "drop_all":
        matched_entries: list[dict[str, Any]] = []
        for entry in inventory:
            if int(entry.get("id", 0) or 0) <= 0:
                continue
            if _is_kept(entry):
                continue
            if item_low is not None and not _matches_substr(entry, item_low):
                continue
            matched_entries.append(entry)

        if not matched_entries:
            return _not_found(op_norm)

        # Column-wise ordering (col 0..3, row 0..6) for fast vertical shift-drop sweeps
        matched_entries.sort(key=lambda e: (int(e.get("slot", 0) or 0) % 4, int(e.get("slot", 0) or 0) // 4))
        batch_slots = [
            {
                "slot": int(e.get("slot", 0) or 0),
                "item_id": int(e.get("id", 0) or 0),
                "item_name": str(e.get("name") or f"Item #{e.get('id', 0)}"),
                "qty": int(e.get("qty", 1) or 1),
                "slot_box": _slot_box(e),
                "shift_click": shift_drop_allowed,
            }
            for e in matched_entries
        ]
        first = batch_slots[0]
        res: dict[str, Any] = {
            "status": "ready",
            "op": op_norm,
            "slot": first["slot"],
            "item_id": first["item_id"],
            "item_name": first["item_name"],
            "qty": first["qty"],
            "action_verb": "Drop",
            "shift_click": shift_drop_allowed,
            "slot_box": first["slot_box"],
            "batch_slots": batch_slots,
            "recommended_wait": ["inv_delta"],
        }
        if not shift_drop_allowed:
            res["warning"] = "shift_drop_disabled_in_settings"
        return res

    # 2. Two-slot use_on (e.g. knife on logs, tinderbox on logs) + selected_widget shortcut
    if op_norm == "use_on":
        target_low = target_item.strip().lower() if (target_item is not None and target_item.strip()) else None
        if item_low is None or target_low is None:
            return _not_found(op_norm)
        src_entry: dict[str, Any] | None = None
        dst_entry: dict[str, Any] | None = None
        for entry in inventory:
            if src_entry is None and _matches_substr(entry, item_low):
                src_entry = entry
                break
        if src_entry is None:
            return _not_found(op_norm)
        src_slot = int(src_entry.get("slot", 0) or 0)
        src_id = int(src_entry.get("id", 0) or 0)
        for entry in inventory:
            if int(entry.get("slot", -1)) == src_slot:
                continue
            if _matches_substr(entry, target_low):
                dst_entry = entry
                break
        if dst_entry is None:
            return _not_found(op_norm)

        sel = inv_state.get("selected_widget") if isinstance(inv_state.get("selected_widget"), dict) else {}
        sel_matches = False
        if bool(sel.get("selected", False)):
            sel_id = sel.get("item_id")
            sel_slot = sel.get("slot")
            sel_name = str(sel.get("name") or "").strip().lower()
            if (sel_id is not None and int(sel_id) == src_id and src_id > 0) or (
                sel_slot is not None and int(sel_slot) == src_slot
            ) or (sel_name and item_low in sel_name):
                sel_matches = True

        return {
            "status": "ready",
            "op": op_norm,
            "slot": src_slot,
            "item_id": src_id,
            "item_name": str(src_entry.get("name") or f"Item #{src_id}"),
            "qty": int(src_entry.get("qty", 1) or 1),
            "action_verb": "Use",
            "shift_click": False,
            "slot_box": _slot_box(src_entry),
            "source_already_selected": sel_matches,
            "target_slot": int(dst_entry.get("slot", 0) or 0),
            "target_item_id": int(dst_entry.get("id", 0) or 0),
            "target_item_name": str(dst_entry.get("name") or f"Item #{dst_entry.get('id', 0)}"),
            "target_slot_box": _slot_box(dst_entry),
            "recommended_wait": ["inv_delta"],
        }

    # 2b. Batch use_on_batch (pairs all matching source+target slots, e.g. 14+14 potions/herbs/darts)
    if op_norm == "use_on_batch":
        target_low = target_item.strip().lower() if (target_item is not None and target_item.strip()) else None
        if item_low is None or target_low is None:
            return _not_found(op_norm)
        src_entries = [e for e in inventory if int(e.get("id", 0) or 0) > 0 and _matches_substr(e, item_low)]
        if not src_entries:
            return _not_found(op_norm)
        src_slot_set = {int(e.get("slot", -1)) for e in src_entries}
        dst_entries = [
            e
            for e in inventory
            if int(e.get("id", 0) or 0) > 0
            and int(e.get("slot", -1)) not in src_slot_set
            and _matches_substr(e, target_low)
        ]
        if not dst_entries:
            return _not_found(op_norm)

        pairs: list[tuple[dict[str, Any], dict[str, Any]]]
        if len(src_entries) == 1:
            pairs = [(src_entries[0], d) for d in dst_entries]
        elif len(dst_entries) == 1:
            pairs = [(s, dst_entries[0]) for s in src_entries]
        else:
            pairs = list(zip(src_entries, dst_entries))

        batch_pairs = [
            {
                "source_slot": int(s.get("slot", 0) or 0),
                "source_item_id": int(s.get("id", 0) or 0),
                "source_item_name": str(s.get("name") or f"Item #{s.get('id', 0)}"),
                "source_box": _slot_box(s),
                "target_slot": int(d.get("slot", 0) or 0),
                "target_item_id": int(d.get("id", 0) or 0),
                "target_item_name": str(d.get("name") or f"Item #{d.get('id', 0)}"),
                "target_box": _slot_box(d),
            }
            for s, d in pairs
        ]
        first_pair = batch_pairs[0]
        return {
            "status": "ready",
            "op": op_norm,
            "slot": first_pair["source_slot"],
            "item_id": first_pair["source_item_id"],
            "item_name": first_pair["source_item_name"],
            "qty": len(batch_pairs),
            "action_verb": "Use",
            "shift_click": False,
            "slot_box": first_pair["source_box"],
            "target_slot": first_pair["target_slot"],
            "target_item_id": first_pair["target_item_id"],
            "target_item_name": first_pair["target_item_name"],
            "target_slot_box": first_pair["target_box"],
            "pair_count": len(batch_pairs),
            "batch_pairs": batch_pairs,
            "recommended_wait": ["inv_delta"],
        }

    # 3. Single-slot ops: drop, eat, drink, equip, use, open, bury, find
    for entry in inventory:
        if keep_lows and op_norm == "drop" and _is_kept(entry):
            continue
        ok, matched_verb = _matches_slot(entry, item_low=item_low, preferred_lows=preferred_lows)
        if not ok:
            continue
        verb = matched_verb or _OP_DEFAULT_VERB[op_norm]
        is_drop = op_norm == "drop"
        res_single: dict[str, Any] = {
            "status": "ready",
            "op": op_norm,
            "slot": int(entry.get("slot", 0) or 0),
            "item_id": int(entry.get("id", 0) or 0),
            "item_name": str(entry.get("name") or f"Item #{entry.get('id', 0)}"),
            "qty": int(entry.get("qty", 1) or 1),
            "action_verb": verb,
            "shift_click": (is_drop and shift_drop_allowed),
            "slot_box": _slot_box(entry),
            "recommended_wait": [] if op_norm == "find" else ["inv_delta"],
        }
        if is_drop and not shift_drop_allowed:
            res_single["warning"] = "shift_drop_disabled_in_settings"
        return res_single

    return _not_found(op_norm)


def plan_object_interact(
    snapshot: dict[str, Any],
    entities: dict[str, Any],
    *,
    name: str,
    action: str | None = None,
    stop_when_full: bool = True,
    max_distance: int = 16,
) -> dict[str, Any]:
    """Plan the next strictly read-only world-object skilling/interaction step."""
    combat = snapshot.get("combat") if isinstance(snapshot.get("combat"), dict) else {}
    if bool(combat.get("in_combat", False)):
        return {
            "status": "interrupt",
            "reason": "combat",
            "combat": dict(combat),
            "recommended_wait": [],
        }

    dismissibles = snapshot.get("dismissible_npcs") if isinstance(snapshot.get("dismissible_npcs"), list) else []
    if dismissibles:
        return {
            "status": "interrupt",
            "reason": "dismissible",
            "dismissible_npcs": list(dismissibles),
            "recommended_wait": [],
        }

    inv = snapshot.get("inventory") if isinstance(snapshot.get("inventory"), list) else []
    inv_meta = snapshot.get("inventory_meta") if isinstance(snapshot.get("inventory_meta"), dict) else compute_inventory_meta(inv)
    if stop_when_full and (bool(inv_meta.get("is_full", False)) or inv_meta.get("free_slots") == 0 or len(inv) >= 28):
        return {
            "status": "inventory_full",
            "inventory_meta": dict(inv_meta),
            "recommended_wait": [],
        }

    player = snapshot.get("player") if isinstance(snapshot.get("player"), dict) else {}
    anim = player.get("animation", -1)
    is_idle = player.get("is_idle")
    if (anim is not None and int(anim) != -1) or (is_idle is False):
        return {
            "status": "busy",
            "animation": int(anim) if anim is not None else -1,
            "idle_ticks": int(player.get("idle_ticks", 0) or 0),
            "recommended_wait": ["idle_ticks=2", "inv_full", "combat", "dismissible"],
        }

    px = int(player.get("x", 0) or 0)
    py = int(player.get("y", 0) or 0)
    pp = int(player.get("plane", 0) or 0)
    max_dist = max(1, int(max_distance))
    name_low = str(name).strip().lower()
    action_low = action.strip().lower() if (action is not None and action.strip()) else None

    raw_objects = entities.get("objects") if isinstance(entities.get("objects"), list) else []
    candidates: list[tuple[int, int, dict[str, Any], str | None, bool]] = []

    for obj in raw_objects:
        if not isinstance(obj, dict):
            continue
        obj_name = str(obj.get("name") or "")
        if name_low and name_low not in obj_name.lower():
            continue

        acts = [str(a).strip() for a in (obj.get("actions") or []) if isinstance(a, str) and a.strip() and a.strip().lower() != "null"]
        matched_verb: str | None = None
        if action_low is not None:
            for a in acts:
                if action_low in a.lower():
                    matched_verb = a
                    break
            if matched_verb is None:
                continue
        else:
            matched_verb = acts[0] if acts else None

        tile = obj.get("tile")
        if isinstance(tile, (list, tuple)) and len(tile) >= 2:
            ox, oy = int(tile[0]), int(tile[1])
            op = int(tile[2]) if len(tile) >= 3 else pp
        elif obj.get("x") is not None and obj.get("y") is not None:
            ox, oy, op = int(obj["x"]), int(obj["y"]), int(obj.get("plane", pp) or 0)
        else:
            ox, oy, op = px, py, pp

        if op != pp:
            continue

        if obj.get("distance") is not None:
            dist = int(obj["distance"])
        elif px != 0 or py != 0:
            dist = max(abs(ox - px), abs(oy - py))
        else:
            dist = 0

        if dist > max_dist:
            continue

        hull_pts = obj.get("hull_points") if isinstance(obj.get("hull_points"), list) else []
        c_pt = obj.get("canvas_point")
        has_pts = bool(hull_pts) or (isinstance(c_pt, (list, tuple)) and len(c_pt) >= 2)
        in_vp = bool(obj["in_viewport"]) if ("in_viewport" in obj and obj["in_viewport"] is not None) else has_pts

        # Prefer in_viewport=True (priority 0) before offscreen (priority 1), then nearest distance
        candidates.append((0 if in_vp else 1, dist, obj, matched_verb, in_vp))

    if not candidates:
        return {
            "status": "depleted_or_missing",
            "query": name,
            "action": action,
            "recommended_wait": ["tick=+2"],
        }

    candidates.sort(key=lambda item: (item[0], item[1]))
    _, best_dist, best_obj, best_verb, best_in_vp = candidates[0]

    hull_pts = best_obj.get("hull_points") if isinstance(best_obj.get("hull_points"), list) else []
    c_pt = best_obj.get("canvas_point")
    aim_points: list[list[int]] = []
    if hull_pts:
        aim_points = [[int(p[0]), int(p[1])] for p in hull_pts if isinstance(p, (list, tuple)) and len(p) >= 2]
    elif isinstance(c_pt, (list, tuple)) and len(c_pt) >= 2:
        aim_points = [[int(c_pt[0]), int(c_pt[1])]]

    if best_in_vp and aim_points:
        return {
            "status": "interact",
            "object": best_obj,
            "action_verb": best_verb,
            "aim_points": aim_points,
            "click_box": best_obj.get("clickbox"),
            "distance": best_dist,
            "recommended_wait": ["xp_drop", "idle_ticks=2", "inv_full", "combat"],
        }

    return {
        "status": "approach_or_rotate",
        "object": best_obj,
        "action_verb": best_verb,
        "distance": best_dist,
        "recommended_wait": ["tick=+1"],
    }
