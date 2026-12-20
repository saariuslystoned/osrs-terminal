"""Read-only W330 maxed-host Portal Nexus registry and planner."""

from __future__ import annotations

import math
import re
from typing import Any


# Portal Nexus landing tiles.  These are the tiles used for route estimation,
# rather than the portal object's tile inside a player-owned house.
PORTAL_NEXUS_DESTINATIONS: dict[str, dict[str, Any]] = {
    "varrock": {"label": "Varrock", "tile": (3212, 3424, 0), "aliases": ("varrock teleport",)},
    "grand_exchange": {"label": "Grand Exchange", "tile": (3165, 3487, 0), "aliases": ("ge", "grand exchange")},
    "lumbridge": {"label": "Lumbridge", "tile": (3222, 3218, 0), "aliases": ("lumbridge teleport",)},
    "falador": {"label": "Falador", "tile": (2965, 3379, 0), "aliases": ("falador teleport",)},
    "camelot": {"label": "Camelot", "tile": (2757, 3477, 0), "aliases": ("camelot teleport",)},
    "seers_village": {"label": "Seers' Village", "tile": (2725, 3485, 0), "aliases": ("seers", "seers village")},
    "ardougne": {"label": "Ardougne", "tile": (2662, 3305, 0), "aliases": ("ardougne teleport",)},
    "watchtower": {"label": "Watchtower", "tile": (2549, 3113, 2), "aliases": ("watch tower",)},
    "yanille": {"label": "Yanille", "tile": (2606, 3093, 0), "aliases": ("yanille teleport",)},
    "kourend_castle": {"label": "Kourend Castle", "tile": (1643, 3673, 0), "aliases": ("kourend", "zeah")},
    "arceuus_library": {"label": "Arceuus Library", "tile": (1633, 3740, 0), "aliases": ("arceuus", "arceuus library")},
    "draynor_manor": {"label": "Draynor Manor", "tile": (3108, 3352, 0), "aliases": ("draynor manor",)},
    "salve_graveyard": {"label": "Salve Graveyard", "tile": (3430, 3460, 0), "aliases": ("salve", "graveyard")},
    "fenkenstrains_castle": {"label": "Fenkenstrain's Castle", "tile": (3505, 3553, 0), "aliases": ("fenkenstrain", "fenkenstrains castle")},
    "west_ardougne": {"label": "West Ardougne", "tile": (2524, 3305, 0), "aliases": ("west ardy", "west ardougne")},
    "harmony_island": {"label": "Harmony Island", "tile": (3799, 2865, 0), "aliases": ("harmony",)},
    "barrows": {"label": "Barrows", "tile": (3565, 3313, 0), "aliases": ("barrows teleport",)},
    "cemetery": {"label": "Cemetery", "tile": (2978, 3753, 0), "aliases": ("cemetery teleport",)},
    "weiss": {"label": "Weiss", "tile": (2859, 3802, 0), "aliases": ("weiss teleport",)},
    "troll_stronghold": {"label": "Troll Stronghold", "tile": (2549, 3658, 0), "aliases": ("troll", "troll stronghold")},
    "catherby": {"label": "Catherby", "tile": (2809, 3439, 0), "aliases": ("catherby teleport",)},
    "waterbirth_island": {"label": "Waterbirth Island", "tile": (2545, 3757, 0), "aliases": ("waterbirth",)},
    "lunar_isle": {"label": "Lunar Isle (Moonclan)", "tile": (2111, 3914, 0), "aliases": ("lunar isle", "moonclan", "lunar")},
    "ape_atoll_dungeon": {"label": "Ape Atoll Dungeon", "tile": (2760, 9103, 0), "aliases": ("ape atoll", "ape dungeon")},
    "kharyrll": {"label": "Kharyrll (Canifis)", "tile": (3495, 3477, 0), "aliases": ("canifis", "kharyrll")},
    "senntisten": {"label": "Senntisten", "tile": (3321, 3335, 0), "aliases": ("senntisten teleport",)},
    "carrallanger": {"label": "Carrallanger", "tile": (3159, 3666, 0), "aliases": ("carrallangar",)},
    "annakarl": {"label": "Annakarl", "tile": (3288, 3886, 0), "aliases": ("annakarl teleport",)},
    "ghorrock": {"label": "Ghorrock", "tile": (2977, 3873, 0), "aliases": ("ghorrock teleport",)},
    "battlefront": {"label": "Battlefront", "tile": (2641, 3653, 0), "aliases": ("battle front",)},
    "mind_altar": {"label": "Mind Altar", "tile": (2793, 4828, 0), "aliases": ("mind altar teleport",)},
}

_KEY_RE = re.compile(r"^\s*([1-9a-z])\s*:\s*(.+?)\s*$", re.IGNORECASE)


def _norm(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _box(raw: Any) -> list[int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            return [int(v) for v in raw]
        except (TypeError, ValueError):
            return None
    return None


def resolve_portal_nexus_destination(dest: Any) -> tuple[str | None, tuple[int, int, int] | None, float]:
    """Resolve a name/alias or return the closest registered landing tile."""
    if isinstance(dest, (list, tuple)) and len(dest) >= 2:
        try:
            wanted = (int(dest[0]), int(dest[1]), int(dest[2]) if len(dest) >= 3 else 0)
        except (TypeError, ValueError):
            return None, None, 0.0
        key, rec = min(
            PORTAL_NEXUS_DESTINATIONS.items(),
            key=lambda item: math.sqrt(sum((item[1]["tile"][i] - wanted[i]) ** 2 for i in range(3))),
        )
        tile = tuple(rec["tile"])
        return key, tile, round(math.sqrt(sum((tile[i] - wanted[i]) ** 2 for i in range(3))), 2)

    raw = str(dest or "").strip()
    if not raw:
        return None, None, 0.0
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) in (2, 3) and all(p.lstrip("-").isdigit() for p in parts):
        return resolve_portal_nexus_destination([int(p) for p in parts])
    needle = _norm(raw)
    for key, rec in PORTAL_NEXUS_DESTINATIONS.items():
        names = (key, rec["label"], *rec.get("aliases", ()))
        if any(needle == _norm(name) for name in names):
            return key, tuple(rec["tile"]), 0.0
    for key, rec in PORTAL_NEXUS_DESTINATIONS.items():
        names = (key, rec["label"], *rec.get("aliases", ()))
        # Permit combined user phrasing such as "Kharyrll / Canifis", while
        # avoiding broad partial matches such as "draynor" -> Draynor Manor.
        if any(_norm(name) in needle for name in names):
            return key, tuple(rec["tile"]), 0.0
    return None, None, 0.0


def _iter_rows(value: Any):
    if isinstance(value, dict):
        for key in ("entries", "rows", "destinations", "options", "widgets"):
            raw = value.get(key)
            if isinstance(raw, list):
                yield from (row for row in raw if isinstance(row, dict))
    elif isinstance(value, list):
        yield from (row for row in value if isinstance(row, dict))


def _row_text(row: dict[str, Any]) -> str:
    return str(row.get("label") or row.get("text") or row.get("name") or row.get("option") or "")


def _live_nexus_row(target_key: str, sources: list[Any]) -> dict[str, Any] | None:
    target = PORTAL_NEXUS_DESTINATIONS[target_key]
    wanted = {_norm(target["label"]), _norm(target_key), *(_norm(a) for a in target.get("aliases", ()))}
    for source in sources:
        for row in _iter_rows(source):
            text = _row_text(row)
            key = _norm(text.split(":", 1)[-1] if ":" in text else text)
            if not any(w == key or w in key or key in w for w in wanted if w):
                continue
            match = _KEY_RE.match(text)
            out = dict(row)
            out["hotkey"] = (match.group(1).lower() if match else row.get("hotkey") or row.get("key"))
            out["row_box"] = _box(row.get("row_box") or row.get("box") or row.get("click_box"))
            return out
    return None


def portal_nexus_next(
    dest: Any,
    *,
    snapshot: dict[str, Any] | None = None,
    poh_state: dict[str, Any] | None = None,
    entities: dict[str, Any] | None = None,
    menu_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Plan the next Portal Nexus observation-only step."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    poh_state = poh_state if isinstance(poh_state, dict) else {}
    key, tile, distance = resolve_portal_nexus_destination(dest)
    if key is None or tile is None:
        return {"schema": "osrs-terminal.portal_nexus.v1", "status": "unknown_dest", "dest": str(dest), "distance_saved_tiles": 0.0}

    pn = poh_state.get("portal_nexus") if isinstance(poh_state.get("portal_nexus"), dict) else {}
    ui_sources = [
        pn,
        snapshot.get("portal_nexus"),
        snapshot.get("portal_nexus_rows"),
        snapshot.get("portal_nexus_widgets"),
        snapshot.get("widgets"),
        snapshot.get("modals"),
        snapshot.get("ui_modals"),
        menu_state,
    ]
    ui_open = bool(poh_state.get("mode") == "portal_nexus" or pn.get("open"))
    ui_open = ui_open or any(isinstance(s, dict) and bool(s.get("open")) and ("nexus" in str(s.get("title", "")).lower() or s is pn) for s in ui_sources)
    if isinstance(menu_state, dict) and menu_state.get("open") and list(_iter_rows(menu_state)):
        ui_open = True
    if ui_open:
        row = _live_nexus_row(key, ui_sources)
        if row is not None:
            return {
                "schema": "osrs-terminal.portal_nexus.v1",
                "status": "select_destination",
                "destination": key,
                "label": PORTAL_NEXUS_DESTINATIONS[key]["label"],
                "landing_tile": list(tile),
                "distance_saved_tiles": distance,
                "hotkey": row.get("hotkey"),
                "row_box": row.get("row_box"),
            }
        return {
            "schema": "osrs-terminal.portal_nexus.v1", "status": "not_found", "destination": key,
            "label": PORTAL_NEXUS_DESTINATIONS[key]["label"], "available": [_row_text(r) for s in ui_sources for r in _iter_rows(s)][:30],
        }

    player = snapshot.get("player") if isinstance(snapshot.get("player"), dict) else {}
    in_poh = bool(player.get("in_poh") or snapshot.get("in_poh") or poh_state.get("in_poh"))
    try:
        in_poh = in_poh or int(player.get("x", 0) or 0) >= 6400
    except (TypeError, ValueError):
        pass
    if in_poh:
        object_rows = list((entities or {}).get("objects") or [])
        object_rows.extend([poh_state.get("portal_nexus_object")] if isinstance(poh_state.get("portal_nexus_object"), dict) else [])
        for obj in object_rows:
            if "portal nexus" not in str(obj.get("name") or "").lower():
                continue
            raw_tile = obj.get("tile")
            if not isinstance(raw_tile, (list, tuple)):
                raw_tile = [obj.get("x"), obj.get("y"), obj.get("plane", 0)]
            if len(raw_tile) < 2 or raw_tile[0] is None or raw_tile[1] is None:
                continue
            return {
                "schema": "osrs-terminal.portal_nexus.v1", "status": "open_nexus",
                "destination": key, "label": PORTAL_NEXUS_DESTINATIONS[key]["label"],
                "object_id": obj.get("object_id", obj.get("id")),
                "tile": [int(raw_tile[0]), int(raw_tile[1]), int(raw_tile[2] or 0)],
                "verb": "Teleport Menu",
                "click_box": _box(obj.get("click_box") or obj.get("box")),
                "landing_tile": list(tile), "distance_saved_tiles": distance,
            }
    return {
        "schema": "osrs-terminal.portal_nexus.v1", "status": "enter_poh",
        "destination": key, "label": PORTAL_NEXUS_DESTINATIONS[key]["label"],
        "landing_tile": list(tile), "distance_saved_tiles": distance,
        "recommended_steps": ["W330 House tab", "Rimmington House Board", "Portal Nexus", PORTAL_NEXUS_DESTINATIONS[key]["label"]],
    }
