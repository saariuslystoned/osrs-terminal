"""Strictly read-only planners for spellbook/alch, prayer, GE-ranked loot, and survival-first combat (v0.3.3).

Unlocks Alch-Questing & Alch-Agility (slot-11 aligned High/Low Alchemy with 5-tick
cooldown tracking), quick/named prayer toggles, Mark-of-Grace + GE-value loot ranking,
and survival-first combat loops. Zero input injection, zero client mutation.
"""

from __future__ import annotations

from typing import Any

from .models import compute_inventory_meta
from .skilling import plan_inventory_op

SPELL_ALIASES: dict[str, str] = {
    "high_alch": "High Level Alchemy",
    "high alch": "High Level Alchemy",
    "ha": "High Level Alchemy",
    "high_level_alchemy": "High Level Alchemy",
    "low_alch": "Low Level Alchemy",
    "low alch": "Low Level Alchemy",
    "la": "Low Level Alchemy",
    "low_level_alchemy": "Low Level Alchemy",
    "varrock": "Varrock Teleport",
    "varrock_teleport": "Varrock Teleport",
    "lumbridge": "Lumbridge Teleport",
    "lumbridge_teleport": "Lumbridge Teleport",
    "falador": "Falador Teleport",
    "falador_teleport": "Falador Teleport",
    "camelot": "Camelot Teleport",
    "camelot_teleport": "Camelot Teleport",
    "ardougne": "Ardougne Teleport",
    "ardougne_teleport": "Ardougne Teleport",
    "house": "Teleport to House",
    "poh": "Teleport to House",
    "teleport_to_house": "Teleport to House",
    "home": "Home Teleport",
    "home_teleport": "Home Teleport",
}

PRAYER_ALIASES: dict[str, str] = {
    "melee": "Protect from Melee",
    "protect_melee": "Protect from Melee",
    "protect_from_melee": "Protect from Melee",
    "missiles": "Protect from Missiles",
    "range": "Protect from Missiles",
    "ranged": "Protect from Missiles",
    "protect_missiles": "Protect from Missiles",
    "protect_from_missiles": "Protect from Missiles",
    "magic": "Protect from Magic",
    "mage": "Protect from Magic",
    "protect_magic": "Protect from Magic",
    "protect_from_magic": "Protect from Magic",
    "piety": "Piety",
    "rigour": "Rigour",
    "augury": "Augury",
    "eagle_eye": "Eagle Eye",
    "eagle eye": "Eagle Eye",
    "mystic_might": "Mystic Might",
    "mystic might": "Mystic Might",
    "chivalry": "Chivalry",
    "smite": "Smite",
    "redemption": "Redemption",
    "retribution": "Retribution",
    "preserve": "Preserve",
    "ultimate_strength": "Ultimate Strength",
    "incredible_reflexes": "Incredible Reflexes",
    "steel_skin": "Steel Skin",
}

DEFAULT_ALWAYS_LOOT: tuple[str, ...] = (
    "Mark of grace",
    "Clue scroll",
    "Brimstone key",
    "Looting bag",
    "Dark totem",
)

_NON_ALCH_DEFAULT_IDS: frozenset[int] = frozenset({561, 554, 995})  # Nature rune, Fire rune, Coins


def _norm_box(raw: Any) -> list[int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            return [int(raw[0]), int(raw[1]), int(raw[2]), int(raw[3])]
        except (TypeError, ValueError):
            return None
    return None


def _norm_point(raw: Any) -> list[int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        try:
            return [int(raw[0]), int(raw[1])]
        except (TypeError, ValueError):
            return None
    return None


def _norm_key(s: str) -> str:
    return " ".join(str(s).strip().lower().replace("_", " ").split())


def _canonical_spell_name(spell: str) -> str:
    raw = str(spell or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    if low in SPELL_ALIASES:
        return SPELL_ALIASES[low]
    norm = _norm_key(raw)
    if norm in SPELL_ALIASES:
        return SPELL_ALIASES[norm]
    return raw


def _canonical_prayer_name(pray: str) -> str:
    raw = str(pray or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    if low in PRAYER_ALIASES:
        return PRAYER_ALIASES[low]
    norm = _norm_key(raw)
    if norm in PRAYER_ALIASES:
        return PRAYER_ALIASES[norm]
    return raw


def _find_named_entry(entries: list[dict[str, Any]], canonical_name: str) -> dict[str, Any] | None:
    needle = _norm_key(canonical_name)
    if not needle:
        return None
    # Exact normalized match first
    for e in entries:
        if not isinstance(e, dict):
            continue
        if _norm_key(str(e.get("name") or "")) == needle:
            return e
    # Substring fallback
    for e in entries:
        if not isinstance(e, dict):
            continue
        if needle in _norm_key(str(e.get("name") or "")):
            return e
    return None


def _has_nature_rune(inventory: list[dict[str, Any]]) -> bool:
    for it in inventory:
        if not isinstance(it, dict):
            continue
        qty = int(it.get("qty", it.get("quantity", 1)) or 0)
        if qty <= 0:
            continue
        iid = int(it.get("id", 0) or 0)
        name = str(it.get("name") or "").lower()
        if iid == 561 or "nature rune" in name:
            return True
    return False


def _find_alch_target(
    inventory: list[dict[str, Any]],
    *,
    target_item: str | None,
    alch_slot: int,
) -> dict[str, Any] | None:
    valid = [
        it
        for it in inventory
        if isinstance(it, dict)
        and int(it.get("id", 0) or 0) > 0
        and int(it.get("qty", it.get("quantity", 1)) or 0) > 0
    ]
    if target_item is not None and str(target_item).strip():
        needle = str(target_item).strip().lower()
        matches = [
            it
            for it in valid
            if needle in str(it.get("name") or "").lower()
            or (needle.isdigit() and str(it.get("id", "")) == needle)
        ]
        if not matches:
            return None
        for m in matches:
            if m.get("slot") is not None and int(m["slot"]) == int(alch_slot):
                return m
        return matches[0]

    # Default: look in alch_slot (slot 11 for zero-mouse-movement Alch-Questing / Alch-Agility)
    for it in valid:
        if it.get("slot") is not None and int(it["slot"]) == int(alch_slot):
            if int(it.get("id", 0) or 0) not in _NON_ALCH_DEFAULT_IDS:
                return it
    return None


def plan_spell_step(
    spells_state: dict[str, Any],
    inv_state: dict[str, Any],
    *,
    spell: str,
    target_item: str | None = None,
    alch_slot: int = 11,
) -> dict[str, Any]:
    """Plan the next strictly read-only spell cast (including slot-11 Alch-Questing/Agility)."""
    canonical = _canonical_spell_name(spell)
    if not canonical:
        return {"status": "spell_not_found", "spell": "", "recommended_wait": []}

    spells = [s for s in (spells_state.get("spells") or []) if isinstance(s, dict)]
    magic_tab_open = bool(spells_state.get("magic_tab_open", False))
    magic_tab_box = _norm_box(spells_state.get("magic_tab_box"))
    spellbook = str(spells_state.get("spellbook") or "standard")

    if canonical in ("High Level Alchemy", "Low Level Alchemy"):
        alch_cd = int(spells_state.get("alch_cooldown_ticks", 0) or 0)
        if alch_cd > 0:
            return {
                "status": "cooldown",
                "spell": canonical,
                "wait_ticks": alch_cd,
                "recommended_wait": [f"tick=+{alch_cd}"],
            }

        req_lvl = 55 if canonical == "High Level Alchemy" else 21
        base_lvl = int(spells_state.get("magic_level", 0) or 0)
        boosted_lvl = int(spells_state.get("magic_boosted", base_lvl) or 0)
        eff_lvl = max(base_lvl, boosted_lvl)
        if eff_lvl < req_lvl:
            return {
                "status": "level_required",
                "spell": canonical,
                "required_level": req_lvl,
                "magic_level": eff_lvl,
                "recommended_wait": [],
            }

        inventory = [it for it in (inv_state.get("inventory") or []) if isinstance(it, dict)]
        if not _has_nature_rune(inventory):
            return {
                "status": "missing_runes",
                "spell": canonical,
                "missing": ["Nature rune"],
                "recommended_wait": [],
            }

        tgt = _find_alch_target(inventory, target_item=target_item, alch_slot=alch_slot)
        if tgt is None:
            return {
                "status": "no_target_item",
                "spell": canonical,
                "alch_slot": int(alch_slot),
                "target_item": target_item,
                "recommended_wait": [],
            }

        if not magic_tab_open:
            return {
                "status": "switch_tab",
                "spell": canonical,
                "key": "F6",
                "tab_box": magic_tab_box,
                "recommended_wait": ["tick=+1"],
            }

        entry = _find_named_entry(spells, canonical)
        tgt_slot = int(tgt.get("slot", alch_slot))
        tgt_box = _norm_box(tgt.get("slot_box") if tgt.get("slot_box") is not None else tgt.get("box"))
        return {
            "status": "cast_on_item",
            "spell": canonical,
            "spell_box": _norm_box(entry.get("box")) if entry else None,
            "widget_id": entry.get("widget_id") if entry else None,
            "target_slot": tgt_slot,
            "target_item_id": int(tgt.get("id", 0) or 0),
            "target_item_name": str(tgt.get("name") or f"Item #{tgt.get('id', 0)}"),
            "target_slot_box": tgt_box,
            "slot_aligned": (tgt_slot == int(alch_slot)),
            "recommended_wait": ["xp_drop=Magic"],
        }

    # Direct-cast spells (teleports, utility, combat spells)
    if not magic_tab_open:
        return {
            "status": "switch_tab",
            "spell": canonical,
            "key": "F6",
            "tab_box": magic_tab_box,
            "recommended_wait": ["tick=+1"],
        }

    entry = _find_named_entry(spells, canonical)
    if spells and entry is None:
        return {
            "status": "spell_not_found",
            "spell": canonical,
            "spellbook": spellbook,
            "recommended_wait": [],
        }

    resolved_name = str(entry.get("name") or canonical) if entry else canonical
    is_tele = "teleport" in resolved_name.lower()
    return {
        "status": "cast",
        "spell": resolved_name,
        "spell_box": _norm_box(entry.get("box")) if entry else None,
        "widget_id": entry.get("widget_id") if entry else None,
        "spellbook": spellbook,
        "recommended_wait": ["plane_changed", "tick=+3"] if is_tele else ["xp_drop=Magic", "tick=+2"],
    }


def plan_prayer_step(
    prayer_state: dict[str, Any],
    *,
    pray: str | None = None,
    quick: bool = False,
    enable: bool = True,
) -> dict[str, Any]:
    """Plan the next strictly read-only prayer toggle (quick-prayer orb or named prayer)."""
    pts = int(prayer_state.get("prayer_points", 0) or 0)
    if pts <= 0:
        return {
            "status": "no_prayer_points",
            "prayer_points": pts,
            "recommended_wait": [],
        }

    want_on = bool(enable)
    if quick or not (pray and str(pray).strip()):
        qp_active = bool(prayer_state.get("quick_prayer_active", False))
        if qp_active == want_on:
            return {
                "status": "already_set",
                "prayer": "quick_prayer",
                "quick": True,
                "enabled": qp_active,
                "recommended_wait": [],
            }
        return {
            "status": "toggle_quick_prayer",
            "prayer": "quick_prayer",
            "quick": True,
            "enable": want_on,
            "click_box": _norm_box(prayer_state.get("quick_prayer_orb_box")),
            "recommended_wait": ["tick=+1"],
        }

    canonical = _canonical_prayer_name(str(pray))
    needle = _norm_key(canonical)
    prayers = [p for p in (prayer_state.get("prayers") or []) if isinstance(p, dict)]
    active_list = [_norm_key(str(a)) for a in (prayer_state.get("active_prayers") or []) if a]
    entry = _find_named_entry(prayers, canonical)

    is_active = any(a == needle or needle in a for a in active_list)
    if entry is not None and entry.get("active") is not None:
        is_active = is_active or bool(entry["active"])

    if is_active == want_on:
        return {
            "status": "already_set",
            "prayer": str(entry.get("name") or canonical) if entry else canonical,
            "quick": False,
            "enabled": is_active,
            "recommended_wait": [],
        }

    if not bool(prayer_state.get("prayer_tab_open", False)):
        return {
            "status": "switch_tab",
            "prayer": str(entry.get("name") or canonical) if entry else canonical,
            "key": "F5",
            "tab_box": _norm_box(prayer_state.get("prayer_tab_box")),
            "recommended_wait": ["tick=+1"],
        }

    if prayers and entry is None:
        return {
            "status": "prayer_not_found",
            "prayer": canonical,
            "recommended_wait": [],
        }

    return {
        "status": "toggle_prayer",
        "prayer": str(entry.get("name") or canonical) if entry else canonical,
        "enable": want_on,
        "click_box": _norm_box(entry.get("box")) if entry else None,
        "recommended_wait": ["tick=+1"],
    }


def _entity_distance(ent: dict[str, Any], px: int, py: int) -> int:
    if ent.get("distance") is not None:
        try:
            return int(ent["distance"])
        except (TypeError, ValueError):
            pass
    tile = ent.get("tile") or ent.get("world_tile")
    if isinstance(tile, (list, tuple)) and len(tile) >= 2:
        return max(abs(int(tile[0]) - px), abs(int(tile[1]) - py))
    if "x" in ent and "y" in ent:
        return max(abs(int(ent["x"]) - px), abs(int(ent["y"]) - py))
    return 999


def _is_stackable_in_inventory(item: dict[str, Any], inventory: list[dict[str, Any]]) -> bool:
    iid = int(item.get("id", 0) or 0)
    if iid <= 0:
        return False
    name = str(item.get("name") or "").lower()
    existing = [it for it in inventory if isinstance(it, dict) and int(it.get("id", 0) or 0) == iid]
    if not existing:
        return False
    if bool(item.get("stackable", False)) or int(item.get("qty", item.get("quantity", 1)) or 1) > 1:
        return True
    if any(int(it.get("qty", it.get("quantity", 1)) or 1) > 1 for it in existing):
        return True
    if iid == 995 or any(tok in name for tok in ("mark of grace", "rune", "coin", "arrow", "bolt", "dart", "feather", "essence")):
        return True
    return False


def plan_loot_step(
    snapshot: dict[str, Any],
    entities: dict[str, Any],
    inv_state: dict[str, Any],
    *,
    min_value_gp: int = 500,
    always_loot: list[str] | None = None,
    max_distance: int = 12,
    price_lookup: dict[int, int] | None = None,
) -> dict[str, Any]:
    """Rank nearby ground items (always-loot first, then GE/HA value) and plan next loot step."""
    player = snapshot.get("player") if isinstance(snapshot.get("player"), dict) else {}
    px = int(player.get("x", 0) or 0)
    py = int(player.get("y", 0) or 0)
    max_d = max(1, int(max_distance))
    min_gp = max(0, int(min_value_gp))

    always_needles: list[str] = [s.lower() for s in DEFAULT_ALWAYS_LOOT]
    if always_loot:
        for extra in always_loot:
            low = str(extra).strip().lower()
            if low and low not in always_needles:
                always_needles.append(low)

    if isinstance(entities, dict) and "ground_items" in entities and entities["ground_items"] is not None:
        raw_ground = entities["ground_items"]
    else:
        raw_ground = snapshot.get("ground_items") or []
    ground_items = [g for g in raw_ground if isinstance(g, dict)]

    ranked: list[tuple[bool, int, int, dict[str, Any], int]] = []
    for g in ground_items:
        dist = _entity_distance(g, px, py)
        if dist > max_d:
            continue
        iid = int(g.get("id", 0) or 0)
        qty = max(1, int(g.get("qty", g.get("quantity", 1)) or 1))
        name = str(g.get("name") or f"Item #{iid}")
        name_low = name.lower()
        is_always = any(n in name_low for n in always_needles)

        if iid == 995:
            unit_gp = 1
        elif price_lookup and iid in price_lookup and int(price_lookup[iid]) > 0:
            unit_gp = int(price_lookup[iid])
        elif g.get("ge_price") is not None and int(g["ge_price"]) > 0:
            unit_gp = int(g["ge_price"])
        elif g.get("ha_price") is not None and int(g["ha_price"]) > 0:
            unit_gp = int(g["ha_price"])
        else:
            unit_gp = 0

        est_val = unit_gp * qty
        if not is_always and est_val < min_gp:
            continue
        ranked.append((not is_always, -est_val, dist, g, est_val))

    if not ranked:
        return {
            "status": "no_loot",
            "item": None,
            "est_value_gp": 0,
            "always_priority": False,
            "click_point": None,
            "distance": None,
            "candidates": 0,
            "recommended_wait": [],
        }

    ranked.sort(key=lambda r: (r[0], r[1], r[2]))
    not_always, _, best_dist, best_item, best_val = ranked[0]
    best_always = not not_always

    hull = best_item.get("hull_points") if isinstance(best_item.get("hull_points"), list) else []
    click_pt = _norm_point(best_item.get("canvas_point")) or (_norm_point(hull[0]) if hull else None)

    inventory = [it for it in (inv_state.get("inventory") or []) if isinstance(it, dict)]
    inv_meta = inv_state.get("inventory_meta") if isinstance(inv_state.get("inventory_meta"), dict) else compute_inventory_meta(inventory)
    free_slots = int(inv_meta.get("free_slots", max(0, 28 - len(inventory))))
    if free_slots <= 0 and not _is_stackable_in_inventory(best_item, inventory):
        return {
            "status": "inventory_full",
            "item": dict(best_item),
            "item_id": int(best_item.get("id", 0) or 0),
            "item_name": str(best_item.get("name") or f"Item #{best_item.get('id', 0)}"),
            "qty": max(1, int(best_item.get("qty", best_item.get("quantity", 1)) or 1)),
            "est_value_gp": best_val,
            "always_priority": best_always,
            "click_point": click_pt,
            "distance": best_dist,
            "candidates": len(ranked),
            "recommended_wait": [],
        }

    return {
        "status": "loot",
        "item": dict(best_item),
        "item_id": int(best_item.get("id", 0) or 0),
        "item_name": str(best_item.get("name") or f"Item #{best_item.get('id', 0)}"),
        "qty": max(1, int(best_item.get("qty", best_item.get("quantity", 1)) or 1)),
        "est_value_gp": best_val,
        "always_priority": best_always,
        "click_point": click_pt,
        "distance": best_dist,
        "candidates": len(ranked),
        "recommended_wait": ["inv_delta"],
    }


def plan_combat_step(
    snapshot: dict[str, Any],
    inv_state: dict[str, Any],
    prayer_state: dict[str, Any],
    entities: dict[str, Any],
    *,
    target: str | None = None,
    eat_hp: int | None = None,
    eat_pct: float = 0.55,
    pray_below: int = 15,
    protect: str | None = None,
    spec_at: int | None = None,
    max_distance: int = 12,
) -> dict[str, Any]:
    """Survival-first read-only combat planner: eat -> drink_prayer -> enable_prayer -> enable_spec -> fighting -> attack."""
    player = snapshot.get("player") if isinstance(snapshot.get("player"), dict) else {}
    combat = snapshot.get("combat") if isinstance(snapshot.get("combat"), dict) else {}
    px = int(player.get("x", 0) or 0)
    py = int(player.get("y", 0) or 0)
    hp = int(player.get("hp", 0) or 0)
    max_hp = int(player.get("max_hp", 0) or 0)

    # 1. HP survival check (highest priority)
    threshold_hp = int(eat_hp) if eat_hp is not None else (int(max_hp * float(eat_pct)) if max_hp > 0 else 0)
    if max_hp > 0 and hp <= threshold_hp:
        eat_plan = plan_inventory_op(inv_state, op="eat")
        if eat_plan.get("status") in ("ready", "switch_tab"):
            return {
                "status": "eat",
                "hp": hp,
                "max_hp": max_hp,
                "threshold_hp": threshold_hp,
                "inv_plan": eat_plan,
                "slot": eat_plan.get("slot"),
                "slot_box": eat_plan.get("slot_box"),
                "item_name": eat_plan.get("item_name"),
                "key": eat_plan.get("key"),
                "tab_box": eat_plan.get("tab_box"),
                "recommended_wait": ["tick=+1"],
            }
        return {
            "status": "retreat_no_food",
            "hp": hp,
            "max_hp": max_hp,
            "threshold_hp": threshold_hp,
            "recommended_wait": [],
        }

    # 2. Prayer restore check (when overhead protect is configured)
    if protect and str(protect).strip():
        p_pts = int(prayer_state.get("prayer_points", player.get("prayer", 0)) or 0)
        if p_pts <= int(pray_below):
            drink_plan: dict[str, Any] | None = None
            for potion in ("prayer potion", "super restore", "blighted super restore", "moonlight moth"):
                cand = plan_inventory_op(inv_state, op="drink", item=potion)
                if cand.get("status") in ("ready", "switch_tab"):
                    drink_plan = cand
                    break
            if drink_plan is not None:
                return {
                    "status": "drink_prayer",
                    "prayer_points": p_pts,
                    "pray_below": int(pray_below),
                    "inv_plan": drink_plan,
                    "slot": drink_plan.get("slot"),
                    "slot_box": drink_plan.get("slot_box"),
                    "item_name": drink_plan.get("item_name"),
                    "key": drink_plan.get("key"),
                    "tab_box": drink_plan.get("tab_box"),
                    "recommended_wait": ["tick=+1"],
                }

        # 3. Overhead prayer active check
        p_plan = plan_prayer_step(prayer_state, pray=protect, enable=True)
        if p_plan.get("status") in ("toggle_prayer", "switch_tab"):
            return {
                "status": "enable_prayer",
                "protect": str(protect),
                "prayer": p_plan.get("prayer"),
                "prayer_plan": p_plan,
                "click_box": p_plan.get("click_box"),
                "key": p_plan.get("key"),
                "tab_box": p_plan.get("tab_box"),
                "recommended_wait": ["tick=+1"],
            }

    # 4. Special attack orb check
    spec_pct = combat.get("special_attack_pct")
    spec_enabled = bool(combat.get("special_attack_enabled", False))
    if spec_at is not None and spec_pct is not None and int(spec_pct) >= int(spec_at) and not spec_enabled:
        return {
            "status": "enable_spec",
            "special_attack_pct": int(spec_pct),
            "spec_at": int(spec_at),
            "click_box": _norm_box(combat.get("spec_orb_box")),
            "recommended_wait": ["tick=+1"],
        }

    # 5. Already fighting check
    interacting = player.get("interacting")
    if interacting:
        return {
            "status": "fighting",
            "interacting": interacting,
            "in_combat": bool(combat.get("in_combat", False)),
            "hp": hp,
            "max_hp": max_hp,
            "recommended_wait": ["idle_ticks=3", "combat"],
        }

    # 6. Select nearest alive target NPC (in_viewport preferred, with hull aim_points)
    if isinstance(entities, dict) and "npcs" in entities and entities["npcs"] is not None:
        raw_npcs = entities["npcs"]
    else:
        raw_npcs = snapshot.get("npcs") or []
    npcs = [n for n in raw_npcs if isinstance(n, dict)]
    max_d = max(1, int(max_distance))
    tgt_low = str(target).strip().lower() if (target is not None and str(target).strip()) else None

    candidates: list[tuple[bool, int, dict[str, Any], int]] = []
    for n in npcs:
        if bool(n.get("is_dead", False)):
            continue
        hr = n.get("health_ratio")
        hs = n.get("health_scale")
        if hr is not None and hs is not None and int(hs) > 0 and int(hr) == 0:
            continue
        dist = _entity_distance(n, px, py)
        if dist > max_d:
            continue
        name = str(n.get("name") or "")
        actions_low = [str(a).strip().lower() for a in (n.get("actions") or []) if a]
        if tgt_low is not None:
            if tgt_low not in name.lower() and not (tgt_low.isdigit() and str(n.get("id", "")) == tgt_low):
                continue
        else:
            if "attack" not in actions_low:
                continue
        in_vp = bool(n.get("in_viewport", False))
        candidates.append((not in_vp, dist, n, dist))

    if not candidates:
        return {
            "status": "no_target",
            "target": target,
            "max_distance": max_d,
            "recommended_wait": ["tick=+2"],
        }

    candidates.sort(key=lambda c: (c[0], c[1]))
    _, _, best_npc, best_dist = candidates[0]
    raw_hull = best_npc.get("hull_points") if isinstance(best_npc.get("hull_points"), list) else []
    aim_points = [pt for pt in (_norm_point(p) for p in raw_hull) if pt is not None]
    click_pt = _norm_point(best_npc.get("canvas_point")) or (aim_points[0] if aim_points else None)
    if not aim_points and click_pt is not None:
        aim_points = [click_pt]

    return {
        "status": "attack",
        "target": dict(best_npc),
        "npc_name": str(best_npc.get("name") or ""),
        "npc_id": best_npc.get("id"),
        "npc_index": best_npc.get("index"),
        "action": "Attack",
        "in_viewport": bool(best_npc.get("in_viewport", False)),
        "distance": best_dist,
        "click_point": click_pt,
        "aim_points": aim_points,
        "recommended_wait": ["combat", "tick=+2"],
    }
