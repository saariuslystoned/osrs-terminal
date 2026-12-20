"""Strictly read-only deterministic planner for OSRS Quest Travel UIs (v0.3.7).

Covers Fairy Rings (Widgets 398/381, varbits 3985..3987), Spirit Trees / Adventure Log
(Widget 187), Gnome Gliders (Widget 138), and Charter Ships (Widget 72).
Python 3.12 stdlib only. Zero input injection, zero client mutation.
"""

from __future__ import annotations

from typing import Any

# Exact OSRS Fairy Ring dial wheels:
# raw 0..3; cw increments (raw + 1) % 4, ccw decrements (raw - 1) % 4
FAIRY_RING_WHEELS: dict[str, tuple[str, str, str, str]] = {
    "left": ("A", "D", "C", "B"),    # varbit 3985: 0=A, 1=D, 2=C, 3=B
    "middle": ("I", "L", "K", "J"),  # varbit 3986: 0=I, 1=L, 2=K, 3=J
    "right": ("P", "S", "R", "Q"),   # varbit 3987: 0=P, 1=S, 2=R, 3=Q
}

# Common OSRS Fairy Ring location names/aliases -> canonical 3-letter code
FAIRY_RING_CODES: dict[str, str] = {
    "edgeville": "DKR",
    "grand_exchange": "DKR",
    "ge": "DKR",
    "canifis": "CKS",
    "morytania": "CKS",
    "slayer_tower": "CKS",
    "zanaris": "BKS",
    "wizards_tower": "DIS",
    "draynor": "DIS",
    "arceuus": "CIS",
    "kourend": "CIS",
    "farming_guild": "CIR",
    "mount_karuulm": "CIR",
    "karuulm": "CIR",
    "yanille": "CIQ",
    "karamja": "CKR",
    "shilo": "CKR",
    "shilo_village": "CKR",
    "ardougne": "BLR",
    "legends_guild": "BLR",
    "rellekka": "AJR",
    "fremennik": "AJR",
    "slayer_cave": "AJR",
    "miscellania": "CIP",
    "zulrah": "BJS",
    "kalphite": "BIQ",
    "chasm_of_fire": "DJR",
    "monastery": "DJP",
    "tower_of_life": "DJP",
    "lumbridge": "BIP",
    "mort_myre": "BKR",
    "myreque": "BKR",
    "piscatoris": "AKQ",
    "lighthouse": "ALP",
    "mudskipper": "AIQ",
    "abyssal": "ALR",
    "sire": "DIP",
    "cosmic": "CKP",
    "feldip": "AKS",
    "sinclair": "CJR",
    "seers": "CJR",
    "camelot": "CJR",
    "mcgrubor": "ALS",
    "keldagrim": "DKS",
    "polar_hunter": "DKS",
    "tzhaar": "BLP",
    "mor_ul_rek": "BLP",
    "karambwan": "DKP",
    "musa_point": "DKP",
}


def _norm_box(raw: Any) -> list[int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            return [int(raw[0]), int(raw[1]), int(raw[2]), int(raw[3])]
        except (TypeError, ValueError):
            return None
    return None


def _state_to_dict(state: Any) -> dict[str, Any]:
    if isinstance(state, dict):
        return state
    to_dict = getattr(state, "to_dict", None)
    if callable(to_dict):
        res = to_dict()
        if isinstance(res, dict):
            return res
    raise TypeError(f"Unsupported travel UI state type: {type(state).__name__}")


def decode_fairy_ring_dial(dial: str, raw: int) -> str:
    """Decode raw varbit value (0..3) for left/middle/right fairy ring dial to letter."""
    wheel = FAIRY_RING_WHEELS[dial]
    return wheel[int(raw) % 4]


def decode_fairy_ring_code(left_raw: int, middle_raw: int, right_raw: int) -> str:
    """Decode (varbit 3985, 3986, 3987) into canonical 3-letter fairy ring code."""
    return (
        decode_fairy_ring_dial("left", left_raw)
        + decode_fairy_ring_dial("middle", middle_raw)
        + decode_fairy_ring_dial("right", right_raw)
    )


def _is_valid_fairy_code(code: str) -> bool:
    c = code.strip().upper()
    if len(c) != 3:
        return False
    return (
        c[0] in FAIRY_RING_WHEELS["left"]
        and c[1] in FAIRY_RING_WHEELS["middle"]
        and c[2] in FAIRY_RING_WHEELS["right"]
    )


def _resolve_fairy_code(target: str, travel_log_entries: list[dict[str, Any]]) -> str | None:
    raw = str(target or "").strip()
    if not raw:
        return None
    compact = raw.replace(" ", "").replace("-", "").upper()
    if _is_valid_fairy_code(compact):
        return compact

    # Check travel log entries by label substring first
    low = raw.lower()
    for entry in travel_log_entries:
        if not isinstance(entry, dict):
            continue
        code = str(entry.get("code") or "").strip().upper()
        label = str(entry.get("label") or "").strip().lower()
        if _is_valid_fairy_code(code) and (label == low or low in label):
            return code

    # Check canonical location map
    key = low.replace("'", "").replace("-", "_").replace(" ", "_")
    if key in FAIRY_RING_CODES:
        return FAIRY_RING_CODES[key]
    for k, code in FAIRY_RING_CODES.items():
        if key in k or low in k.replace("_", " "):
            return code
    return None


def _infer_active_ui(d: dict[str, Any]) -> str:
    active = str(d.get("active_ui") or "").strip().lower()
    if active in ("fairy_ring", "spirit_tree", "glider", "charter", "minigame_tab"):
        return active
    for key in ("fairy_ring", "spirit_tree", "glider", "charter", "minigame_tab"):
        sub = d.get(key)
        if isinstance(sub, dict) and bool(sub.get("open", False)):
            return key
    return "none"


def _minimal_dial_step(dial_name: str, dial_info: dict[str, Any], target_letter: str) -> dict[str, Any] | None:
    wheel = FAIRY_RING_WHEELS[dial_name]
    if target_letter not in wheel:
        return None
    cur_letter = str(dial_info.get("letter") or "").strip().upper()
    if cur_letter in wheel:
        cur_raw = wheel.index(cur_letter)
    else:
        cur_raw = int(dial_info.get("raw", 0) or 0) % 4
        cur_letter = wheel[cur_raw]
    target_raw = wheel.index(target_letter)
    if cur_raw == target_raw:
        return None

    cw_steps = (target_raw - cur_raw) % 4
    ccw_steps = (cur_raw - target_raw) % 4
    cw_box = _norm_box(dial_info.get("cw_box"))
    ccw_box = _norm_box(dial_info.get("ccw_box"))

    if ccw_steps < cw_steps:
        direction = "ccw"
        clicks = ccw_steps
        click_box = ccw_box
    elif cw_steps < ccw_steps:
        direction = "cw"
        clicks = cw_steps
        click_box = cw_box
    else:
        # Tie at 2 clicks: prefer clockwise when box available, else ccw
        if cw_box is not None or ccw_box is None:
            direction = "cw"
            clicks = cw_steps
            click_box = cw_box
        else:
            direction = "ccw"
            clicks = ccw_steps
            click_box = ccw_box

    return {
        "dial": dial_name,
        "current": cur_letter,
        "target": target_letter,
        "direction": direction,
        "clicks": clicks,
        "click_box": click_box,
    }


def plan_travel_ui_step(
    state: Any,
    target: str,
    *,
    inventory_coins: int | None = None,
) -> dict[str, Any]:
    """Deterministic read-only step planner for Fairy Rings, Spirit Trees, Gliders & Charter Ships."""
    d = _state_to_dict(state)
    active_ui = _infer_active_ui(d)
    tgt = str(target or "").strip()

    if active_ui == "none":
        return {
            "status": "not_open",
            "active_ui": "none",
            "target": tgt,
            "click_box": None,
            "recommended_wait": ["tick=+1"],
        }

    # 1. Fairy Ring (Widgets 398 + 381, varbits 3985..3987)
    if active_ui == "fairy_ring":
        fr = d.get("fairy_ring") if isinstance(d.get("fairy_ring"), dict) else {}
        dials = fr.get("dials") if isinstance(fr.get("dials"), dict) else {}
        confirm_box = _norm_box(fr.get("confirm_box"))
        log_entries = [e for e in (fr.get("travel_log_entries") or []) if isinstance(e, dict)]

        # Resolve current 3-letter code (prefer live dial letters/raws when available)
        dial_letters: list[str] = []
        for dn in ("left", "middle", "right"):
            di = dials.get(dn) if isinstance(dials.get(dn), dict) else {}
            l_str = str(di.get("letter") or "").strip().upper()
            if l_str in FAIRY_RING_WHEELS[dn]:
                dial_letters.append(l_str)
            elif "raw" in di and di["raw"] is not None:
                dial_letters.append(decode_fairy_ring_dial(dn, int(di["raw"])))
        raw_cur_code = str(fr.get("current_code") or "").strip().upper()
        cur_code = "".join(dial_letters) if len(dial_letters) == 3 else raw_cur_code

        target_code = _resolve_fairy_code(tgt, log_entries)
        if target_code is None:
            return {
                "status": "invalid_target",
                "active_ui": "fairy_ring",
                "target": tgt,
                "current_code": cur_code,
                "click_box": None,
                "recommended_wait": [],
            }

        # Already dialled to target_code -> confirm teleport!
        if cur_code == target_code:
            return {
                "status": "click_confirm",
                "active_ui": "fairy_ring",
                "code": target_code,
                "current_code": cur_code,
                "click_box": confirm_box,
                "recommended_wait": ["plane_changed", "tick=+3"],
            }

        # Direct 1-click travel log shortcut if target_code is visible with a valid box
        for entry in log_entries:
            ecode = str(entry.get("code") or "").strip().upper()
            ebox = _norm_box(entry.get("box"))
            if ecode == target_code and ebox is not None:
                return {
                    "status": "click_travel_log",
                    "active_ui": "fairy_ring",
                    "code": target_code,
                    "current_code": cur_code,
                    "label": str(entry.get("label") or ""),
                    "favorite": bool(entry.get("favorite", False)),
                    "click_box": ebox,
                    "recommended_wait": ["tick=+1"],
                }

        # Minimal CW/CCW clicks per dial (max 2 clicks each)
        dial_plan: list[dict[str, Any]] = []
        for idx, dn in enumerate(("left", "middle", "right")):
            di = dials.get(dn) if isinstance(dials.get(dn), dict) else {}
            if not di and len(cur_code) == 3:
                di = {"letter": cur_code[idx]}
            step = _minimal_dial_step(dn, di, target_code[idx])
            if step is not None:
                dial_plan.append(step)

        if not dial_plan:
            return {
                "status": "click_confirm",
                "active_ui": "fairy_ring",
                "code": target_code,
                "current_code": cur_code,
                "click_box": confirm_box,
                "recommended_wait": ["plane_changed", "tick=+3"],
            }

        first = dial_plan[0]
        return {
            "status": "turn_dial",
            "active_ui": "fairy_ring",
            "code": target_code,
            "current_code": cur_code,
            "dial": first["dial"],
            "direction": first["direction"],
            "clicks": first["clicks"],
            "click_box": first["click_box"],
            "total_clicks_remaining": sum(int(s["clicks"]) for s in dial_plan),
            "dial_plan": dial_plan,
            "recommended_wait": ["tick=+1"],
        }

    # 2. Spirit Tree / Adventure Log (Widget 187) & Modern Multi-Column Teleport Menu (Widget 947)
    if active_ui == "spirit_tree":
        st = d.get("spirit_tree") if isinstance(d.get("spirit_tree"), dict) else {}
        options = [o for o in (st.get("options") or []) if isinstance(o, dict)]
        _menu_aliases = {
            "wc guild": "woodcutting guild",
            "woodcutting_guild": "woodcutting guild",
            "farming_guild": "farming guild",
            "fishing_guild": "fishing guild",
            "mining_guild": "mining guild",
            "crafting_guild": "crafting guild",
            "cooking_guild": "cooking guild",
            "ge": "grand exchange",
            "grand_exchange": "grand exchange",
            "wt": "wintertodt",
            "tog": "tears of guthix",
            "corp": "corporeal beast",
        }
        needle = _menu_aliases.get(tgt.lower(), tgt.lower().replace("_", " "))
        hit: dict[str, Any] | None = None
        if needle:
            for o in options:
                if str(o.get("hotkey") or "").strip().lower() == needle or str(o.get("label") or "").strip().lower() == needle:
                    hit = o
                    break
            if hit is None:
                for o in options:
                    if needle in str(o.get("label") or "").strip().lower():
                        hit = o
                        break
        elif options:
            hit = options[0]

        if hit is None:
            return {
                "status": "not_found",
                "active_ui": "spirit_tree",
                "target": tgt,
                "available": [str(o.get("label") or "") for o in options[:16]],
                "click_box": None,
                "recommended_wait": [],
            }
        if hit.get("enabled") is False:
            return {
                "status": "locked",
                "active_ui": "spirit_tree",
                "label": str(hit.get("label") or ""),
                "hotkey": hit.get("hotkey"),
                "click_box": None,
                "recommended_wait": [],
            }
        hotkey = str(hit.get("hotkey") or "").strip()
        box = _norm_box(hit.get("box"))
        if hotkey:
            return {
                "status": "press_key",
                "active_ui": "spirit_tree",
                "key": hotkey,
                "hotkey": hotkey,
                "label": str(hit.get("label") or ""),
                "click_box": box,
                "recommended_wait": ["plane_changed", "tick=+3"],
            }
        return {
            "status": "click_row",
            "active_ui": "spirit_tree",
            "label": str(hit.get("label") or ""),
            "click_box": box,
            "recommended_wait": ["plane_changed", "tick=+3"],
        }

    # 3. Gnome Glider (Widget 138)
    if active_ui == "glider":
        gl = d.get("glider") if isinstance(d.get("glider"), dict) else {}
        dests = [x for x in (gl.get("destinations") or []) if isinstance(x, dict)]
        needle = tgt.lower()
        hit = None
        if needle:
            for x in dests:
                fields = [
                    str(x.get("name") or "").strip().lower(),
                    str(x.get("location") or "").strip().lower(),
                    str(x.get("code") or "").strip().lower(),
                ]
                if needle in fields:
                    hit = x
                    break
            if hit is None:
                for x in dests:
                    fields = [
                        str(x.get("name") or "").strip().lower(),
                        str(x.get("location") or "").strip().lower(),
                        str(x.get("code") or "").strip().lower(),
                    ]
                    if any(needle in f for f in fields if f):
                        hit = x
                        break
        elif dests:
            hit = dests[0]

        if hit is None:
            return {
                "status": "not_found",
                "active_ui": "glider",
                "target": tgt,
                "available": [f"{x.get('name', '')} ({x.get('location', '')})".strip() for x in dests[:12]],
                "click_box": None,
                "recommended_wait": [],
            }
        return {
            "status": "click_destination",
            "active_ui": "glider",
            "name": str(hit.get("name") or ""),
            "location": str(hit.get("location") or ""),
            "code": str(hit.get("code") or ""),
            "click_box": _norm_box(hit.get("box")),
            "recommended_wait": ["plane_changed", "tick=+3"],
        }

    # 4. Minigame Group Finder / Teleport Tab (Widgets 76 / 707)
    if active_ui == "minigame_tab":
        mg = d.get("minigame_tab") if isinstance(d.get("minigame_tab"), dict) else {}
        cooldown_s = int(mg.get("cooldown_s", 0) or 0)
        if cooldown_s > 0:
            return {
                "status": "cooldown",
                "active_ui": "minigame_tab",
                "cooldown_s": cooldown_s,
                "selected_activity": str(mg.get("selected_activity") or ""),
                "click_box": None,
                "recommended_wait": [],
            }
        selected = str(mg.get("selected_activity") or "").strip()
        needle = tgt.lower()
        teleport_box = _norm_box(mg.get("teleport_box"))
        dropdown_box = _norm_box(mg.get("dropdown_box"))
        activities = [a for a in (mg.get("activities") or []) if isinstance(a, dict)]

        if not needle or (selected and (selected.lower() == needle or needle in selected.lower())):
            return {
                "status": "click_teleport",
                "active_ui": "minigame_tab",
                "activity": selected or tgt,
                "click_box": teleport_box,
                "recommended_wait": ["plane_changed", "tick=+5"],
            }

        hit_act: dict[str, Any] | None = None
        for a in activities:
            nm = str(a.get("name") or "").strip().lower()
            if nm == needle:
                hit_act = a
                break
        if hit_act is None:
            for a in activities:
                if needle in str(a.get("name") or "").strip().lower():
                    hit_act = a
                    break
        if hit_act is not None and _norm_box(hit_act.get("box")) is not None:
            return {
                "status": "select_activity",
                "active_ui": "minigame_tab",
                "activity": str(hit_act.get("name") or ""),
                "click_box": _norm_box(hit_act.get("box")),
                "recommended_wait": ["tick=+1"],
            }
        if dropdown_box is not None:
            return {
                "status": "open_dropdown",
                "active_ui": "minigame_tab",
                "target": tgt,
                "selected_activity": selected,
                "click_box": dropdown_box,
                "recommended_wait": ["tick=+1"],
            }
        return {
            "status": "not_found",
            "active_ui": "minigame_tab",
            "target": tgt,
            "available": [str(a.get("name") or "") for a in activities[:16]],
            "click_box": None,
            "recommended_wait": [],
        }

    # 5. Charter Ship (Widget 72)
    ch = d.get("charter") if isinstance(d.get("charter"), dict) else {}
    dests = [x for x in (ch.get("destinations") or []) if isinstance(x, dict)]
    needle = tgt.lower()
    hit = None
    if needle:
        for x in dests:
            if str(x.get("name") or "").strip().lower() == needle:
                hit = x
                break
        if hit is None:
            for x in dests:
                if needle in str(x.get("name") or "").strip().lower():
                    hit = x
                    break
    elif dests:
        hit = dests[0]

    if hit is None:
        return {
            "status": "not_found",
            "active_ui": "charter",
            "target": tgt,
            "available": [str(x.get("name") or "") for x in dests[:16]],
            "click_box": None,
            "recommended_wait": [],
        }
    fare_gp = int(hit.get("fare_gp", 0) or 0)
    if hit.get("enabled") is False:
        return {
            "status": "locked",
            "active_ui": "charter",
            "name": str(hit.get("name") or ""),
            "fare_gp": fare_gp,
            "click_box": None,
            "recommended_wait": [],
        }
    if inventory_coins is not None and fare_gp > 0 and int(inventory_coins) < fare_gp:
        return {
            "status": "insufficient_coins",
            "active_ui": "charter",
            "name": str(hit.get("name") or ""),
            "fare_gp": fare_gp,
            "inventory_coins": int(inventory_coins),
            "deficit_gp": fare_gp - int(inventory_coins),
            "click_box": None,
            "recommended_wait": [],
        }
    return {
        "status": "click_destination",
        "active_ui": "charter",
        "name": str(hit.get("name") or ""),
        "fare_gp": fare_gp,
        "click_box": _norm_box(hit.get("box")),
        "recommended_wait": ["dialogue", "plane_changed", "tick=+3"],
    }
