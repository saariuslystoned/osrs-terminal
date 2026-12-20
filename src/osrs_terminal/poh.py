"""Strictly read-only planners for W330 PoH (52/17/590) & UI Modals (Cutscene/Quest Scroll/Welcome/World Switcher) (v0.3.6).

Zero input injection, zero client mutation, Python 3.12 stdlib only.
"""

from __future__ import annotations

from typing import Any


def _is_genuine_int(raw: Any) -> bool:
    return isinstance(raw, int) and not isinstance(raw, bool)


def _norm_box(raw: Any) -> list[int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            if any(isinstance(v, bool) for v in raw):
                return None
            x, y, w, h = int(raw[0]), int(raw[1]), int(raw[2]), int(raw[3])
            if w <= 0 or h <= 0:
                return None
            return [x, y, w, h]
        except (TypeError, ValueError):
            return None
    return None


def _infer_tier(host: dict[str, Any], tier_key: str, bool_key: str) -> int:
    if tier_key in host and host[tier_key] is not None:
        raw = host[tier_key]
        if isinstance(raw, bool):
            return 1 if raw else 0
        try:
            return max(0, int(raw))
        except (TypeError, ValueError):
            return 0
    return 1 if bool(host.get(bool_key, False)) else 0


def _infer_poh_mode(poh_state: dict[str, Any]) -> str:
    raw_mode = str(poh_state.get("mode") or "").strip().lower()
    if raw_mode in ("house_board", "portal_nexus", "jewellery_box"):
        return raw_mode
    hb = poh_state.get("house_board") if isinstance(poh_state.get("house_board"), dict) else {}
    if bool(hb.get("open", False)):
        return "house_board"
    pn = poh_state.get("portal_nexus") if isinstance(poh_state.get("portal_nexus"), dict) else {}
    if bool(pn.get("open", False)):
        return "portal_nexus"
    jb = poh_state.get("jewellery_box") if isinstance(poh_state.get("jewellery_box"), dict) else {}
    if bool(jb.get("open", False)):
        return "jewellery_box"
    return "closed"


def _match_entry(entries: list[dict[str, Any]], target: str | None) -> dict[str, Any] | None:
    if not entries:
        return None
    if not target or not str(target).strip():
        return entries[0]
    needle = str(target).strip().lower()
    # Exact key or label first
    for e in entries:
        if str(e.get("key") or "").strip().lower() == needle:
            return e
        if str(e.get("label") or "").strip().lower() == needle:
            return e
    # Substring match on label or category
    for e in entries:
        if needle in str(e.get("label") or "").strip().lower():
            return e
    for e in entries:
        if needle in str(e.get("category") or "").strip().lower():
            return e
    return None


def plan_poh_step(
    poh_state: dict[str, Any],
    *,
    target: str | None = None,
    prefer_visit_last: bool = True,
    require_altar: bool = False,
    min_pool_tier: int = 0,
    min_jewellery_tier: int = 0,
) -> dict[str, Any]:
    """Plan the next strictly read-only W330 PoH step (house_board / portal_nexus / jewellery_box / closed)."""
    mode = _infer_poh_mode(poh_state)

    if mode == "house_board":
        hb = poh_state.get("house_board") if isinstance(poh_state.get("house_board"), dict) else {}
        min_pool = int(min_pool_tier) if _is_genuine_int(min_pool_tier) else max(0, int(min_pool_tier or 0))
        min_jbox = int(min_jewellery_tier) if _is_genuine_int(min_jewellery_tier) else max(0, int(min_jewellery_tier or 0))
        visit_last_box = _norm_box(hb.get("visit_last_box"))
        if prefer_visit_last and visit_last_box is not None and not require_altar and min_pool <= 0 and min_jbox <= 0:
            return {
                "status": "visit_last",
                "mode": "house_board",
                "click_box": visit_last_box,
                "recommended_wait": ["plane_changed", "tick=+3"],
            }

        hosts = [h for h in (hb.get("hosts") or []) if isinstance(h, dict)]
        eligible: list[tuple[int, dict[str, Any], int, int, list[int] | None]] = []
        eligible_clickable: list[tuple[int, dict[str, Any], int, int, list[int]]] = []
        for fallback_idx, h in enumerate(hosts):
            has_altar = bool(h.get("gilded_altar", False))
            if require_altar and not has_altar:
                continue
            pool_tier = _infer_tier(h, "pool_tier", "pool")
            jbox_tier = _infer_tier(h, "jewellery_box_tier", "jewellery_box")
            if pool_tier < min_pool or jbox_tier < min_jbox:
                continue
            raw_idx = h.get("index")
            row_index = raw_idx if _is_genuine_int(raw_idx) else fallback_idx
            enter_box = _norm_box(h.get("enter_box"))
            reason = h.get("enter_box_reason")
            needs_scroll = h.get("needs_scroll") is True
            eligible.append((row_index, h, pool_tier, jbox_tier, enter_box))
            if enter_box is not None and not needs_scroll and reason not in ("scrolled", "ambiguous"):
                eligible_clickable.append((row_index, h, pool_tier, jbox_tier, enter_box))

        if eligible_clickable:
            _, best, _, _, best_box = min(
                eligible_clickable,
                key=lambda item: (
                    -int(bool(item[1].get("gilded_altar", False))),
                    -int(item[2]),
                    -int(item[3]),
                    -int(bool(item[1].get("nexus", False))),
                    int(item[0]),
                    str(item[1].get("host_name") or "").lower(),
                ),
            )
            return {
                "status": "enter_host",
                "mode": "house_board",
                "host": dict(best),
                "host_name": best.get("host_name"),
                "click_box": best_box,
                "recommended_wait": ["plane_changed", "tick=+3"],
            }

        if any(h.get("needs_scroll") is True or h.get("enter_box_reason") == "scrolled" for _, h, _, _, _ in eligible):
            return {
                "status": "scroll_house_board",
                "mode": "house_board",
                "click_box": None,
                "recommended_wait": ["tick=+1"],
            }

        if any(
            h.get("enter_box_reason") == "ambiguous" or (box is None and not bool(h.get("needs_scroll", False)))
            for _, h, _, _, box in eligible
        ):
            return {
                "status": "ambiguous_house_board",
                "mode": "house_board",
                "click_box": None,
                "recommended_wait": [],
            }

        return {
            "status": "no_matching_host",
            "mode": "house_board",
            "require_altar": bool(require_altar),
            "min_pool_tier": min_pool,
            "min_jewellery_tier": min_jbox,
            "click_box": None,
            "recommended_wait": [],
        }

    if mode == "portal_nexus":
        pn = poh_state.get("portal_nexus") if isinstance(poh_state.get("portal_nexus"), dict) else {}
        entries = [e for e in (pn.get("entries") or []) if isinstance(e, dict)]
        hit = _match_entry(entries, target)
        if hit is not None:
            return {
                "status": "select_nexus",
                "mode": "portal_nexus",
                "key": hit.get("key"),
                "label": hit.get("label"),
                "click_box": _norm_box(hit.get("box")),
                "recommended_wait": ["plane_changed", "tick=+3"],
            }
        return {
            "status": "not_found",
            "mode": "portal_nexus",
            "target": target,
            "available": [str(e.get("label") or "") for e in entries[:15]],
            "click_box": None,
            "recommended_wait": [],
        }

    if mode == "jewellery_box":
        jb = poh_state.get("jewellery_box") if isinstance(poh_state.get("jewellery_box"), dict) else {}
        entries = [e for e in (jb.get("entries") or []) if isinstance(e, dict)]
        hit = _match_entry(entries, target)
        if hit is not None:
            return {
                "status": "select_jewellery",
                "mode": "jewellery_box",
                "key": hit.get("key"),
                "label": hit.get("label"),
                "category": hit.get("category"),
                "click_box": _norm_box(hit.get("box")),
                "recommended_wait": ["plane_changed", "tick=+3"],
            }
        return {
            "status": "not_found",
            "mode": "jewellery_box",
            "target": target,
            "available": [str(e.get("label") or "") for e in entries[:15]],
            "click_box": None,
            "recommended_wait": [],
        }

    return {
        "status": "closed",
        "mode": "closed",
        "click_box": None,
        "recommended_wait": ["poh_open"],
    }


def plan_ui_modal_step(
    modals_state: dict[str, Any],
    *,
    target_world: int | None = None,
    allow_unsafe_worlds: bool = False,
) -> dict[str, Any]:
    """Plan the next strictly read-only UI modal action (Cutscene -> Quest Scroll -> Welcome -> World Switcher -> clear)."""
    if bool(modals_state.get("in_cutscene", False)):
        return {
            "status": "wait_cutscene",
            "in_cutscene": True,
            "click_box": None,
            "recommended_wait": ["cutscene_end"],
        }

    qs = modals_state.get("quest_scroll") if isinstance(modals_state.get("quest_scroll"), dict) else {}
    if bool(qs.get("open", False)):
        return {
            "status": "close_quest_scroll",
            "title": str(qs.get("title") or ""),
            "click_box": _norm_box(qs.get("close_box")),
            "key": "Escape",
            "recommended_wait": ["tick=+1"],
        }

    welcome = modals_state.get("welcome_screen") if isinstance(modals_state.get("welcome_screen"), dict) else {}
    if bool(welcome.get("open", False)):
        return {
            "status": "click_play",
            "click_box": _norm_box(welcome.get("play_box")),
            "recommended_wait": ["tick=+2"],
        }

    ws = modals_state.get("world_switcher") if isinstance(modals_state.get("world_switcher"), dict) else {}
    if target_world is not None and bool(ws.get("open", False)):
        if _is_genuine_int(target_world):
            want_w = target_world
        elif isinstance(target_world, bool):
            return {
                "status": "unknown_world_metadata",
                "world": None,
                "click_box": None,
                "recommended_wait": [],
            }
        else:
            try:
                want_w = int(target_world)
            except (TypeError, ValueError):
                return {
                    "status": "unknown_world_metadata",
                    "world": None,
                    "click_box": None,
                    "recommended_wait": [],
                }

        cur_w = ws.get("current_world")
        if _is_genuine_int(cur_w) and cur_w == want_w:
            return {
                "status": "already_on_world",
                "world": want_w,
                "click_box": None,
                "recommended_wait": [],
            }

        worlds = [w for w in (ws.get("worlds") or []) if isinstance(w, dict)]
        for w in worlds:
            raw_w = w.get("world")
            if not _is_genuine_int(raw_w) or raw_w != want_w:
                continue
            meta_src = w.get("metadata_source")
            members = w.get("members")
            players = w.get("players")
            world_types = w.get("world_types")
            types_valid = (
                isinstance(world_types, list)
                and all(isinstance(t, str) and bool(t.strip()) for t in world_types)
            )
            if (
                meta_src != "world_list"
                or not isinstance(members, bool)
                or not (_is_genuine_int(players) and players >= 0)
                or not types_valid
                or members != ("MEMBERS" in world_types)
            ):
                return {
                    "status": "unknown_world_metadata",
                    "world": want_w,
                    "click_box": None,
                    "recommended_wait": [],
                }
            if not allow_unsafe_worlds and not set(world_types).issubset({"MEMBERS"}):
                return {
                    "status": "unsafe_world",
                    "world": want_w,
                    "world_types": list(world_types),
                    "click_box": None,
                    "recommended_wait": [],
                }
            return {
                "status": "select_world",
                "world": want_w,
                "members": members,
                "players": players,
                "activity": w.get("activity"),
                "world_types": list(world_types),
                "metadata_source": "world_list",
                "click_box": _norm_box(w.get("box")),
                "recommended_wait": ["tick=+5"],
            }
        return {
            "status": "scroll_world_switcher",
            "world": want_w,
            "click_box": None,
            "recommended_wait": ["tick=+1"],
        }

    return {
        "status": "clear",
        "click_box": None,
        "recommended_wait": [],
    }
