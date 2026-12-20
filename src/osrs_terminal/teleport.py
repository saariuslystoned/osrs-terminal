"""Strictly read-only sub-ms multi-modal Dijkstra teleport planner & GE repricer (v0.3.4).

Python 3.12 stdlib only (heapq + math). Zero input injection, zero client mutation.
"""

from __future__ import annotations

import heapq
import math
import re
import time
from typing import Any

from .models import LANDMARKS
from .portal_nexus import PORTAL_NEXUS_DESTINATIONS, resolve_portal_nexus_destination

# Canonical coordinates for 30+ major OSRS travel hubs: name -> (x, y, plane)
TRAVEL_HUBS: dict[str, tuple[int, int, int]] = {
    "lumbridge": (3222, 3218, 0),
    "draynor": (3093, 3244, 0),
    "wizards_tower": (3109, 3164, 0),
    "varrock": (3213, 3424, 0),
    "grand_exchange": (3165, 3487, 0),
    "falador": (2965, 3378, 0),
    "rimmington": (2957, 3214, 0),
    "port_sarim": (3023, 3208, 0),
    "al_kharid": (3293, 3174, 0),
    "emirs_arena": (3315, 3234, 0),
    "edgeville": (3087, 3496, 0),
    "barbarian_village": (3082, 3420, 0),
    "champions_guild": (3191, 3362, 0),
    "karamja": (2918, 3176, 0),
    "ardougne": (2662, 3305, 0),
    "camelot": (2757, 3477, 0),
    "seers_village": (2725, 3485, 0),
    "catherby": (2809, 3439, 0),
    "yanille": (2606, 3093, 0),
    "canifis": (3495, 3488, 0),
    "gnome_stronghold": (2461, 3444, 0),
    "burthorpe": (2899, 3544, 0),
    "barbarian_outpost": (2520, 3571, 0),
    "ferox_enclave": (3135, 3629, 0),
    "castle_wars": (2440, 3090, 0),
    "wintertodt": (1630, 3944, 0),
    "fossil_island": (3764, 3869, 0),
    "kourend": (1643, 3673, 0),
    "farming_guild": (1249, 3718, 0),
    "fishing_guild": (2611, 3392, 0),
    "mining_guild": (3019, 3339, 0),
    "crafting_guild": (2933, 3289, 0),
    "cooking_guild": (3143, 3440, 0),
    "woodcutting_guild": (1662, 3505, 0),
    "lands_end": (1504, 3419, 0),
    "warriors_guild": (2882, 3546, 0),
    "monastery": (2606, 3221, 0),
    "ranging_guild": (2657, 3439, 0),
    "corporeal_beast": (2966, 4382, 2),
    "tears_of_guthix": (3244, 9502, 2),
}

HUB_ALIASES: dict[str, str] = {
    "ge": "grand_exchange",
    "alkharid": "al_kharid",
    "al kharid": "al_kharid",
    "draynor village": "draynor",
    "draynor_village": "draynor",
    "wizards tower": "wizards_tower",
    "wizard_tower": "wizards_tower",
    "ferox": "ferox_enclave",
    "cwars": "castle_wars",
    "castle wars": "castle_wars",
    "champions guild": "champions_guild",
    "barbarian village": "barbarian_village",
    "barbarian outpost": "barbarian_outpost",
    "gnome stronghold": "gnome_stronghold",
    "tree gnome stronghold": "gnome_stronghold",
    "port sarim": "port_sarim",
    "seers": "seers_village",
    "seers village": "seers_village",
    "fossil island": "fossil_island",
    "emirs arena": "emirs_arena",
    "duel arena": "emirs_arena",
    "farming guild": "farming_guild",
    "fishing guild": "fishing_guild",
    "mining guild": "mining_guild",
    "crafting guild": "crafting_guild",
    "cooking guild": "cooking_guild",
    "woodcutting guild": "woodcutting_guild",
    "wc guild": "woodcutting_guild",
    "lands end": "lands_end",
    "land's end": "lands_end",
    "warriors guild": "warriors_guild",
    "ranging guild": "ranging_guild",
    "corporeal beast": "corporeal_beast",
    "corp": "corporeal_beast",
    "tears of guthix": "tears_of_guthix",
    "tog": "tears_of_guthix",
    "wt": "wintertodt",
    "zeah": "kourend",
}

# Landmass partitions so walking never crosses oceans
_HUB_LANDMASS: dict[str, str] = {
    "karamja": "karamja",
    "wintertodt": "zeah",
    "kourend": "zeah",
    "farming_guild": "zeah",
    "woodcutting_guild": "zeah",
    "lands_end": "zeah",
    "fossil_island": "fossil_island",
}

# W330 PoH Nexus + Ornate Jewellery Box + Digsite Pendant destinations (1 slot = 20+ hubs!)
_W330_POH_DESTS: tuple[tuple[str, str], ...] = (
    ("grand_exchange", "Jewellery Box -> Grand Exchange"),
    ("varrock", "Portal Nexus -> Varrock"),
    ("lumbridge", "Portal Nexus -> Lumbridge"),
    ("falador", "Portal Nexus -> Falador"),
    ("camelot", "Portal Nexus -> Camelot"),
    ("ardougne", "Portal Nexus -> Ardougne"),
    ("catherby", "Portal Nexus -> Catherby"),
    ("canifis", "Portal Nexus -> Kharyrll (Canifis)"),
    ("yanille", "Portal Nexus -> Watchtower / Yanille"),
    ("kourend", "Portal Nexus -> Kourend Castle"),
    ("edgeville", "Jewellery Box -> Edgeville"),
    ("draynor", "Jewellery Box -> Draynor Village"),
    ("al_kharid", "Jewellery Box -> Al Kharid"),
    ("karamja", "Jewellery Box -> Karamja"),
    ("burthorpe", "Jewellery Box -> Burthorpe"),
    ("barbarian_outpost", "Jewellery Box -> Barbarian Outpost"),
    ("corporeal_beast", "Jewellery Box -> Corporeal Beast"),
    ("tears_of_guthix", "Jewellery Box -> Tears of Guthix"),
    ("wintertodt", "Jewellery Box -> Wintertodt Camp"),
    ("ferox_enclave", "Jewellery Box -> Ferox Enclave"),
    ("castle_wars", "Jewellery Box -> Castle Wars"),
    ("emirs_arena", "Jewellery Box -> Emir's Arena"),
    ("fishing_guild", "Jewellery Box -> Fishing Guild"),
    ("mining_guild", "Jewellery Box -> Mining Guild"),
    ("crafting_guild", "Jewellery Box -> Crafting Guild"),
    ("cooking_guild", "Jewellery Box -> Cooking Guild"),
    ("woodcutting_guild", "Jewellery Box -> Woodcutting Guild"),
    ("farming_guild", "Jewellery Box -> Farming Guild"),
    ("warriors_guild", "Jewellery Box -> Warriors' Guild"),
    ("champions_guild", "Jewellery Box -> Champions' Guild"),
    ("fossil_island", "Mounted Digsite Pendant -> Fossil Island"),
    ("gnome_stronghold", "Spirit Tree -> Tree Gnome Stronghold"),
    ("rimmington", "Exit W330 PoH Portal -> Rimmington"),
)

# City teleport tabs in inventory: (substring, hub, label)
_CITY_TABS: tuple[tuple[str, str, str], ...] = (
    ("varrock teleport", "varrock", "Varrock teleport"),
    ("lumbridge teleport", "lumbridge", "Lumbridge teleport"),
    ("falador teleport", "falador", "Falador teleport"),
    ("camelot teleport", "camelot", "Camelot teleport"),
    ("ardougne teleport", "ardougne", "Ardougne teleport"),
)

# Charged jewellery definitions: (name_prefix, [(hub, option_text), ...])
_JEWELLERY_TELEPORTS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "amulet of glory",
        (
            ("edgeville", "Edgeville"),
            ("draynor", "Draynor Village"),
            ("al_kharid", "Al Kharid"),
            ("karamja", "Karamja"),
        ),
    ),
    (
        "ring of dueling",
        (
            ("ferox_enclave", "Ferox Enclave"),
            ("castle_wars", "Castle Wars"),
            ("emirs_arena", "Emir's Arena"),
        ),
    ),
    (
        "games necklace",
        (
            ("burthorpe", "Burthorpe"),
            ("barbarian_outpost", "Barbarian Outpost"),
            ("corporeal_beast", "Corporeal Beast"),
            ("tears_of_guthix", "Tears of Guthix"),
            ("wintertodt", "Wintertodt Camp"),
        ),
    ),
    (
        "ring of wealth",
        (
            ("grand_exchange", "Grand Exchange"),
            ("falador", "Falador Park"),
        ),
    ),
    (
        "skills necklace",
        (
            ("fishing_guild", "Fishing Guild"),
            ("mining_guild", "Mining Guild"),
            ("crafting_guild", "Crafting Guild"),
            ("cooking_guild", "Cooking Guild"),
            ("woodcutting_guild", "Woodcutting Guild"),
            ("farming_guild", "Farming Guild"),
        ),
    ),
    (
        "combat bracelet",
        (
            ("warriors_guild", "Warriors' Guild"),
            ("champions_guild", "Champions' Guild"),
            ("monastery", "Monastery"),
            ("ranging_guild", "Ranging Guild"),
        ),
    ),
)

# Standard Spellbook teleports: (spell_name, hub, magic_req, {rune_type: qty})
_STANDARD_SPELL_TELEPORTS: tuple[tuple[str, str, int, dict[str, int]], ...] = (
    ("Varrock Teleport", "varrock", 25, {"law": 1, "air": 3, "fire": 1}),
    ("Lumbridge Teleport", "lumbridge", 31, {"law": 1, "air": 3, "earth": 1}),
    ("Falador Teleport", "falador", 37, {"law": 1, "air": 3, "water": 1}),
    ("Camelot Teleport", "camelot", 45, {"law": 1, "air": 5}),
    ("Ardougne Teleport", "ardougne", 51, {"law": 2, "water": 2}),
)

_RUNE_ITEM_MAP: dict[str, tuple[str, ...]] = {
    "law rune": ("law",),
    "air rune": ("air",),
    "water rune": ("water",),
    "earth rune": ("earth",),
    "fire rune": ("fire",),
    "dust rune": ("air", "earth"),
    "smoke rune": ("air", "fire"),
    "mist rune": ("air", "water"),
    "steam rune": ("water", "fire"),
    "lava rune": ("earth", "fire"),
    "mud rune": ("water", "earth"),
}

_STAFF_ELEMENTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("staff of air", ("air",)),
    ("air battlestaff", ("air",)),
    ("mystic air staff", ("air",)),
    ("staff of fire", ("fire",)),
    ("fire battlestaff", ("fire",)),
    ("mystic fire staff", ("fire",)),
    ("staff of water", ("water",)),
    ("water battlestaff", ("water",)),
    ("mystic water staff", ("water",)),
    ("staff of earth", ("earth",)),
    ("earth battlestaff", ("earth",)),
    ("mystic earth staff", ("earth",)),
    ("dust battlestaff", ("air", "earth")),
    ("mystic dust staff", ("air", "earth")),
    ("smoke battlestaff", ("air", "fire")),
    ("mystic smoke staff", ("air", "fire")),
    ("mist battlestaff", ("air", "water")),
    ("mystic mist staff", ("air", "water")),
    ("steam battlestaff", ("water", "fire")),
    ("mystic steam staff", ("water", "fire")),
    ("lava battlestaff", ("earth", "fire")),
    ("mystic lava staff", ("earth", "fire")),
    ("mud battlestaff", ("water", "earth")),
    ("mystic mud staff", ("water", "earth")),
)

_FAIRY_RING_HUBS: tuple[str, ...] = (
    "edgeville",
    "lumbridge",
    "wizards_tower",
    "yanille",
    "canifis",
    "karamja",
    "ardougne",
    "kourend",
    "farming_guild",
)

_SPIRIT_TREE_HUBS: tuple[str, ...] = (
    "grand_exchange",
    "gnome_stronghold",
    "ardougne",
    "farming_guild",
    "karamja",
)

_GLIDER_HUBS: tuple[str, ...] = (
    "gnome_stronghold",
    "al_kharid",
    "karamja",
    "yanille",
)

_CANOE_STATIONS: tuple[str, ...] = (
    "lumbridge",
    "champions_guild",
    "barbarian_village",
    "edgeville",
)

_CHARGE_RE = re.compile(r"\(([1-8]|e|t[1-6])\)")


def _norm_box(raw: Any) -> list[int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            return [int(raw[0]), int(raw[1]), int(raw[2]), int(raw[3])]
        except (TypeError, ValueError):
            return None
    return None


def _landmass_for_tile(x: int, y: int, hub_name: str | None = None) -> str:
    if hub_name and hub_name in _HUB_LANDMASS:
        return _HUB_LANDMASS[hub_name]
    if x < 1900:
        return "zeah"
    if x > 3550 and y > 3650:
        return "fossil_island"
    if 2690 <= x <= 2990 and y < 3200:
        return "karamja"
    return "mainland"


def _resolve_destination(dest: str | tuple[int, int, int] | list[int]) -> tuple[str | None, tuple[int, int, int] | None]:
    if isinstance(dest, (tuple, list)) and len(dest) >= 2:
        try:
            x, y = int(dest[0]), int(dest[1])
            p = int(dest[2]) if len(dest) >= 3 else 0
            return f"({x},{y},{p})", (x, y, p)
        except (TypeError, ValueError):
            return None, None
    raw = str(dest or "").strip()
    if not raw:
        return None, None
    # Support "x,y" or "x,y,p"
    if "," in raw:
        parts = [p.strip() for p in raw.split(",")]
        if len(parts) in (2, 3) and all(p.lstrip("-").isdigit() for p in parts):
            x, y = int(parts[0]), int(parts[1])
            p = int(parts[2]) if len(parts) == 3 else 0
            return f"({x},{y},{p})", (x, y, p)
    portal_key, portal_coord, _ = resolve_portal_nexus_destination(raw)
    if portal_key is not None and portal_coord is not None:
        return portal_key, portal_coord
    key = raw.lower().replace("'", "").replace("-", "_").strip()
    key_u = "_".join(key.split())
    if key_u in TRAVEL_HUBS:
        return key_u, TRAVEL_HUBS[key_u]
    if key in HUB_ALIASES:
        hub = HUB_ALIASES[key]
        return hub, TRAVEL_HUBS[hub]
    if key_u in HUB_ALIASES:
        hub = HUB_ALIASES[key_u]
        return hub, TRAVEL_HUBS[hub]
    if key_u in LANDMARKS:
        return key_u, LANDMARKS[key_u]
    # Substring match across hubs
    for hname, coord in TRAVEL_HUBS.items():
        if key_u in hname or key in hname.replace("_", " "):
            return hname, coord
    return None, None


def _is_charged_jewellery(name: str) -> bool:
    low = name.lower()
    if "(eternal)" in low or "eternal glory" in low:
        return True
    return bool(_CHARGE_RE.search(low))


def _collect_runes_and_staves(
    inventory: list[dict[str, Any]],
    equipment: list[dict[str, Any]],
) -> tuple[dict[str, int], set[str]]:
    runes: dict[str, int] = {}
    infinite: set[str] = set()
    for it in inventory:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip().lower()
        qty = int(it.get("qty", it.get("quantity", 1)) or 0)
        if qty <= 0:
            continue
        for rname, elems in _RUNE_ITEM_MAP.items():
            if name == rname or rname in name:
                for el in elems:
                    runes[el] = runes.get(el, 0) + qty
        for sname, elems in _STAFF_ELEMENTS:
            if sname in name:
                infinite.update(elems)
    for eq in equipment:
        if not isinstance(eq, dict):
            continue
        name = str(eq.get("name") or "").strip().lower()
        for sname, elems in _STAFF_ELEMENTS:
            if sname in name:
                infinite.update(elems)
    return runes, infinite


def _has_fairy_staff(inventory: list[dict[str, Any]], equipment: list[dict[str, Any]]) -> bool:
    for it in list(inventory) + list(equipment):
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").lower()
        if "dramen staff" in name or "lunar staff" in name:
            return True
    return False


def plan_teleport_route(
    snapshot: dict[str, Any],
    inv_state: dict[str, Any],
    equip_state: dict[str, Any],
    spells_state: dict[str, Any],
    *,
    dest: str | tuple[int, int, int],
    unlocked_networks: list[str] | None = None,
    allow_home_tele: bool = True,
) -> dict[str, Any]:
    """Sub-ms multi-modal Dijkstra teleport & travel planner (strictly read-only)."""
    t0 = time.perf_counter()
    dest_label, dest_coord = _resolve_destination(dest)
    if dest_coord is None or dest_label is None:
        return {
            "status": "unknown_dest",
            "dest": str(dest),
            "total_s": None,
            "walk_only_s": None,
            "time_saved_s": 0.0,
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "steps": [],
            "next_action": None,
            "missing_high_roi_unlocks": [],
        }

    player = snapshot.get("player") if isinstance(snapshot.get("player"), dict) else {}
    px = int(player.get("x", 0) or 0)
    py = int(player.get("y", 0) or 0)
    pp = int(player.get("plane", 0) or 0)
    if px == 0 and py == 0:
        px, py, pp = 3222, 3218, 0
    dx, dy, dp = dest_coord

    run_energy = int(round(float(player.get("run_energy", 50) or 0)))
    sec_per_tile = 0.32 if run_energy >= 15 else 0.55

    direct_dist = math.hypot(dx - px, dy - py)
    start_lm = _landmass_for_tile(px, py)
    dest_lm = _landmass_for_tile(dx, dy, dest_label if dest_label in TRAVEL_HUBS else None)

    if pp == dp and max(abs(dx - px), abs(dy - py)) <= 8:
        return {
            "status": "arrived",
            "dest": dest_label,
            "dest_tile": [dx, dy, dp],
            "start_tile": [px, py, pp],
            "total_s": 0.0,
            "walk_only_s": 0.0,
            "time_saved_s": 0.0,
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "steps": [],
            "next_action": None,
            "missing_high_roi_unlocks": [],
        }

    inventory = [it for it in (inv_state.get("inventory") or []) if isinstance(it, dict)]
    equipment = [eq for eq in (equip_state.get("equipment") or []) if isinstance(eq, dict)]
    if not equipment and isinstance(snapshot.get("equipment"), list):
        equipment = [eq for eq in snapshot["equipment"] if isinstance(eq, dict)]

    # Build node coordinates: "__start__", "__dest__", and every hub in TRAVEL_HUBS
    nodes: dict[str, tuple[int, int, int, str]] = {
        "__start__": (px, py, pp, start_lm),
        "__dest__": (dx, dy, dp, dest_lm),
    }
    for hname, (hx, hy, hp) in TRAVEL_HUBS.items():
        nodes[hname] = (hx, hy, hp, _landmass_for_tile(hx, hy, hname))
    for hname, rec in PORTAL_NEXUS_DESTINATIONS.items():
        hx, hy, hp = rec["tile"]
        nodes.setdefault(hname, (hx, hy, hp, _landmass_for_tile(hx, hy, hname)))

    adj: dict[str, list[tuple[str, float, dict[str, Any]]]] = {n: [] for n in nodes}

    def _add_edge(u: str, v: str, cost_s: float, meta: dict[str, Any]) -> None:
        adj[u].append((v, float(cost_s), meta))

    # 1. Walking/running edges on the same landmass
    # Connect __start__ -> __dest__ and every hub on same landmass, and every hub -> __dest__ on same landmass
    def _walk_cost(a: tuple[int, int, int, str], b: tuple[int, int, int, str]) -> float:
        tiles = math.hypot(b[0] - a[0], b[1] - a[1])
        return round(tiles * sec_per_tile, 2)

    walk_only_s: float | None = None
    if start_lm == dest_lm:
        walk_only_s = round(direct_dist * sec_per_tile, 1)
        _add_edge(
            "__start__",
            "__dest__",
            walk_only_s,
            {"mode": "walk", "from": "start", "to": dest_label, "tiles": int(round(direct_dist)), "cost_s": walk_only_s},
        )

    for hname, hinfo in nodes.items():
        if hname in ("__start__", "__dest__"):
            continue
        if hinfo[3] == start_lm:
            w_s = _walk_cost(nodes["__start__"], hinfo)
            tiles = int(round(math.hypot(hinfo[0] - px, hinfo[1] - py)))
            _add_edge("__start__", hname, w_s, {"mode": "walk", "from": "start", "to": hname, "tiles": tiles, "cost_s": w_s})
        if hinfo[3] == dest_lm:
            w_s = _walk_cost(hinfo, nodes["__dest__"])
            tiles = int(round(math.hypot(dx - hinfo[0], dy - hinfo[1])))
            _add_edge(hname, "__dest__", w_s, {"mode": "walk", "from": hname, "to": dest_label, "tiles": tiles, "cost_s": w_s})

    # Local hub-to-hub walking (within 220 tiles on same landmass)
    hub_names = list(TRAVEL_HUBS.keys())
    for i, h1 in enumerate(hub_names):
        n1 = nodes[h1]
        for h2 in hub_names[i + 1 :]:
            n2 = nodes[h2]
            if n1[3] != n2[3]:
                continue
            d_tiles = math.hypot(n2[0] - n1[0], n2[1] - n1[1])
            if d_tiles <= 220.0:
                c = round(d_tiles * sec_per_tile, 2)
                _add_edge(h1, h2, c, {"mode": "walk", "from": h1, "to": h2, "tiles": int(round(d_tiles)), "cost_s": c})
                _add_edge(h2, h1, c, {"mode": "walk", "from": h2, "to": h1, "tiles": int(round(d_tiles)), "cost_s": c})

    # 2. Hydrate instant/global teleport edges from __start__ based on live inventory, equipment & spells
    has_poh_tab = False
    player_in_poh = bool(player.get("in_poh") or snapshot.get("in_poh") or px >= 6400)
    in_rimmington = 2945 <= px <= 2975 and 3195 <= py <= 3235 and pp == 0
    has_glory = False
    has_dueling = False
    has_fairy = False

    # 2a. Inventory items: W330 House tab, City tabs, Charged jewellery, Chronicle
    for it in inventory:
        iid = int(it.get("id", 0) or 0)
        name = str(it.get("name") or "")
        low = name.lower()
        qty = int(it.get("qty", it.get("quantity", 1)) or 0)
        if iid <= 0 or qty <= 0:
            continue
        slot = it.get("slot")
        sbox = _norm_box(it.get("slot_box") if it.get("slot_box") is not None else it.get("box"))

        if iid == 8013 or "teleport to house" in low:
            has_poh_tab = True
            for hub, rec in PORTAL_NEXUS_DESTINATIONS.items():
                if hub in nodes:
                    _add_edge(
                        "__start__",
                        hub,
                        14.0,
                        {
                            "mode": "poh_tab" if hub in {h for h, _ in _W330_POH_DESTS} else "poh_portal_nexus",
                            "item_source": "inventory",
                            "item_name": name or "Teleport to house",
                            "item_id": iid,
                            "slot": slot,
                            "slot_box": sbox,
                            "option": "Break",
                            "via": f"Portal Nexus -> {rec['label']}",
                            "portal_nexus_destination": rec["label"],
                            "to": hub,
                            "cost_s": 14.0,
                        },
                    )
            # Preserve the other W330 house fixtures (jewellery box, pendant,
            # spirit tree, and the house exit) in the general route graph.
            for hub, via in _W330_POH_DESTS:
                if hub in PORTAL_NEXUS_DESTINATIONS or hub not in nodes:
                    continue
                _add_edge(
                    "__start__",
                    hub,
                    14.0,
                    {
                        "mode": "poh_fixture",
                        "item_source": "inventory",
                        "item_name": name or "Teleport to house",
                        "item_id": iid,
                        "slot": slot,
                        "slot_box": sbox,
                        "option": "Outside" if hub == "rimmington" else "Break",
                        "via": via,
                        "to": hub,
                        "cost_s": 14.0,
                    },
                )
            continue

        for sub, hub, label in _CITY_TABS:
            if sub in low and hub in nodes:
                _add_edge(
                    "__start__",
                    hub,
                    4.0,
                    {
                        "mode": "teleport_tab",
                        "item_source": "inventory",
                        "item_name": name or label,
                        "item_id": iid,
                        "slot": slot,
                        "slot_box": sbox,
                        "option": "Break",
                        "to": hub,
                        "cost_s": 4.0,
                    },
                )

        if "chronicle" in low:
            _add_edge(
                "__start__",
                "champions_guild",
                4.5,
                {
                    "mode": "item_teleport",
                    "item_source": "inventory",
                    "item_name": name,
                    "item_id": iid,
                    "slot": slot,
                    "slot_box": sbox,
                    "option": "Teleport",
                    "to": "champions_guild",
                    "cost_s": 4.5,
                },
            )

        if _is_charged_jewellery(name):
            for prefix, dests in _JEWELLERY_TELEPORTS:
                if prefix in low:
                    if "glory" in prefix:
                        has_glory = True
                    elif "dueling" in prefix:
                        has_dueling = True
                    for hub, opt in dests:
                        if hub in nodes:
                            _add_edge(
                                "__start__",
                                hub,
                                4.5,
                                {
                                    "mode": "jewellery",
                                    "item_source": "inventory",
                                    "item_name": name,
                                    "item_id": iid,
                                    "slot": slot,
                                    "slot_box": sbox,
                                    "option": opt,
                                    "to": hub,
                                    "cost_s": 4.5,
                                },
                            )

    # A player already in a PoH can inspect/use its Nexus without a house tab.
    # Rimmington is the W330 entry area; entering the house remains a manual,
    # read-only recommendation represented as a route edge.
    if player_in_poh or in_rimmington:
        for hub, rec in PORTAL_NEXUS_DESTINATIONS.items():
            if hub in nodes:
                _add_edge(
                    "__start__",
                    hub,
                    4.0 if player_in_poh else 8.0,
                    {
                        "mode": "poh_portal_nexus",
                        "option": "Teleport Menu" if player_in_poh else "Enter house -> Portal Nexus",
                        "via": f"Portal Nexus -> {rec['label']}",
                        "portal_nexus_destination": rec["label"],
                        "to": hub,
                        "cost_s": 4.0 if player_in_poh else 8.0,
                    },
                )

    # 2b. Worn Equipment: Charged jewellery + Chronicle
    for eq in equipment:
        iid = int(eq.get("id", 0) or 0)
        name = str(eq.get("name") or "")
        low = name.lower()
        if iid <= 0 and not name:
            continue
        slot = eq.get("slot")
        slot_name = eq.get("slot_name")
        sbox = _norm_box(eq.get("slot_box") if eq.get("slot_box") is not None else eq.get("box"))

        if "chronicle" in low:
            _add_edge(
                "__start__",
                "champions_guild",
                4.0,
                {
                    "mode": "item_teleport",
                    "item_source": "equipment",
                    "item_name": name,
                    "item_id": iid,
                    "slot": slot,
                    "slot_name": slot_name,
                    "slot_box": sbox,
                    "option": "Teleport",
                    "to": "champions_guild",
                    "cost_s": 4.0,
                },
            )

        if _is_charged_jewellery(name):
            for prefix, dests in _JEWELLERY_TELEPORTS:
                if prefix in low:
                    if "glory" in prefix:
                        has_glory = True
                    elif "dueling" in prefix:
                        has_dueling = True
                    for hub, opt in dests:
                        if hub in nodes:
                            _add_edge(
                                "__start__",
                                hub,
                                3.5,
                                {
                                    "mode": "jewellery",
                                    "item_source": "equipment",
                                    "item_name": name,
                                    "item_id": iid,
                                    "slot": slot,
                                    "slot_name": slot_name,
                                    "slot_box": sbox,
                                    "option": opt,
                                    "to": hub,
                                    "cost_s": 3.5,
                                },
                            )

    # 2c. Standard Spellbook Teleports + Home Teleport
    spellbook = str(spells_state.get("spellbook") or "standard").lower()
    magic_lvl = max(
        int(spells_state.get("magic_level", 1) or 1),
        int(spells_state.get("magic_boosted", 1) or 1),
    )
    spell_boxes = {
        str(s.get("name") or "").lower(): _norm_box(s.get("box"))
        for s in (spells_state.get("spells") or [])
        if isinstance(s, dict) and s.get("name")
    }
    if spellbook == "standard":
        if allow_home_tele:
            _add_edge(
                "__start__",
                "lumbridge",
                16.0,
                {
                    "mode": "spell",
                    "spell": "Home Teleport",
                    "spell_box": spell_boxes.get("home teleport"),
                    "to": "lumbridge",
                    "cost_s": 16.0,
                },
            )
        runes, infinite_elems = _collect_runes_and_staves(inventory, equipment)
        for sp_name, hub, req_lvl, req_runes in _STANDARD_SPELL_TELEPORTS:
            if magic_lvl < req_lvl:
                continue
            can_cast = True
            for el, qty_req in req_runes.items():
                if el in infinite_elems:
                    continue
                if runes.get(el, 0) < qty_req:
                    can_cast = False
                    break
            if can_cast and hub in nodes:
                _add_edge(
                    "__start__",
                    hub,
                    4.5,
                    {
                        "mode": "spell",
                        "spell": sp_name,
                        "spell_box": spell_boxes.get(sp_name.lower()),
                        "to": hub,
                        "cost_s": 4.5,
                    },
                )

    # 2d. F2P Ships / Ferries & River Lum Canoes
    _add_edge(
        "port_sarim",
        "karamja",
        12.0,
        {"mode": "ship", "from": "port_sarim", "to": "karamja", "option": "Pay-fare (30gp)", "cost_s": 12.0},
    )
    _add_edge(
        "karamja",
        "port_sarim",
        12.0,
        {"mode": "ship", "from": "karamja", "to": "port_sarim", "option": "Pay-fare (30gp)", "cost_s": 12.0},
    )

    skills = snapshot.get("skills") if isinstance(snapshot.get("skills"), dict) else {}
    wc_info = skills.get("Woodcutting") if isinstance(skills.get("Woodcutting"), dict) else {}
    wc_lvl = int(wc_info.get("level", 1) or 1)
    canoe_reach = 3 if wc_lvl >= 57 else (3 if wc_lvl >= 42 else (2 if wc_lvl >= 27 else (1 if wc_lvl >= 12 else 0)))
    if canoe_reach > 0:
        for i, s1 in enumerate(_CANOE_STATIONS):
            for j, s2 in enumerate(_CANOE_STATIONS):
                if i != j and abs(i - j) <= canoe_reach:
                    _add_edge(
                        s1,
                        s2,
                        14.0,
                        {"mode": "canoe", "from": s1, "to": s2, "option": "Paddle canoe", "cost_s": 14.0},
                    )

    # 2e. Quest Networks (fairy_rings, spirit_trees, gliders)
    unlocked_set = {str(u).strip().lower() for u in (unlocked_networks or []) if str(u).strip()}
    if "fairy_rings" in unlocked_set or _has_fairy_staff(inventory, equipment):
        has_fairy = True
        for h1 in _FAIRY_RING_HUBS:
            for h2 in _FAIRY_RING_HUBS:
                if h1 != h2:
                    _add_edge(
                        h1,
                        h2,
                        8.0,
                        {"mode": "fairy_ring", "from": h1, "to": h2, "option": "Configure fairy ring", "cost_s": 8.0},
                    )
    if "spirit_trees" in unlocked_set:
        for h1 in _SPIRIT_TREE_HUBS:
            for h2 in _SPIRIT_TREE_HUBS:
                if h1 != h2:
                    _add_edge(
                        h1,
                        h2,
                        7.0,
                        {"mode": "spirit_tree", "from": h1, "to": h2, "option": "Travel spirit tree", "cost_s": 7.0},
                    )
    if "gliders" in unlocked_set:
        for h1 in _GLIDER_HUBS:
            for h2 in _GLIDER_HUBS:
                if h1 != h2:
                    _add_edge(
                        h1,
                        h2,
                        9.0,
                        {"mode": "glider", "from": h1, "to": h2, "option": "Glider", "cost_s": 9.0},
                    )

    # 3. Dijkstra shortest path (__start__ -> __dest__)
    dist_map: dict[str, float] = {"__start__": 0.0}
    prev_map: dict[str, tuple[str, dict[str, Any]]] = {}
    pq: list[tuple[float, str]] = [(0.0, "__start__")]

    while pq:
        cur_cost, u = heapq.heappop(pq)
        if cur_cost > dist_map.get(u, float("inf")):
            continue
        if u == "__dest__":
            break
        for v, edge_cost, meta in adj.get(u, ()):
            nc = cur_cost + edge_cost
            if nc < dist_map.get(v, float("inf")):
                dist_map[v] = nc
                prev_map[v] = (u, meta)
                heapq.heappush(pq, (nc, v))

    query_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    if "__dest__" not in dist_map:
        return {
            "status": "unknown_dest",
            "dest": dest_label,
            "dest_tile": [dx, dy, dp],
            "start_tile": [px, py, pp],
            "total_s": None,
            "walk_only_s": walk_only_s,
            "time_saved_s": 0.0,
            "query_ms": query_ms,
            "steps": [],
            "next_action": None,
            "missing_high_roi_unlocks": [
                "Teleport to house tablet (W330 PoH Nexus + Jewellery Box -> 20+ hubs)",
                "Fairy rings (Dramen/Lunar staff)",
            ],
        }

    # Reconstruct step list (drop zero-tile walk edges)
    raw_steps: list[dict[str, Any]] = []
    cur = "__dest__"
    while cur != "__start__":
        p_node, meta = prev_map[cur]
        if not (meta.get("mode") == "walk" and int(meta.get("tiles", 0) or 0) == 0):
            raw_steps.append(dict(meta))
        cur = p_node
    raw_steps.reverse()

    total_s = round(dist_map["__dest__"], 1)
    time_saved_s = round(max(0.0, walk_only_s - total_s), 1) if walk_only_s is not None else 0.0
    used_teleport = any(s.get("mode") != "walk" for s in raw_steps)
    status = "teleport" if used_teleport else "walk"

    missing_unlocks: list[str] = []
    if total_s > 25.0:
        if not has_poh_tab:
            missing_unlocks.append("W330 Teleport to house tablet (1 slot -> 20+ hubs in ~14s)")
        if not has_glory:
            missing_unlocks.append("Amulet of glory (Edgeville/Draynor/Al Kharid/Karamja)")
        if not has_dueling:
            missing_unlocks.append("Ring of dueling (Ferox Enclave/Castle Wars/Emir's Arena)")
        if not has_fairy:
            missing_unlocks.append("Fairy rings (Dramen/Lunar staff)")

    return {
        "status": status,
        "dest": dest_label,
        "dest_tile": [dx, dy, dp],
        "start_tile": [px, py, pp],
        "total_s": total_s,
        "walk_only_s": walk_only_s,
        "time_saved_s": time_saved_s,
        "query_ms": query_ms,
        "steps": raw_steps,
        "next_action": raw_steps[0] if raw_steps else None,
        "missing_high_roi_unlocks": missing_unlocks[:3],
    }


def plan_ge_reprice(
    ge_state: dict[str, Any],
    market: dict[str, Any],
    *,
    bump_pct: int = 5,
) -> dict[str, Any]:
    """Inspect active BUYING/SELLING GE slots vs Wiki prices and flag stale offers for repricing."""
    pct = max(0, int(bump_pct))
    slots = [s for s in (ge_state.get("slots") or []) if isinstance(s, dict)]
    latest = market.get("latest") if isinstance(market, dict) and isinstance(market.get("latest"), dict) else {}
    h1 = market.get("h1") if isinstance(market, dict) and isinstance(market.get("h1"), dict) else {}

    active_offers = 0
    stale_offers: list[dict[str, Any]] = []

    for sl in slots:
        st = str(sl.get("state") or "EMPTY").strip().upper()
        if st not in ("BUYING", "SELLING"):
            continue
        active_offers += 1
        iid = int(sl.get("item_id", 0) or 0)
        if iid <= 0:
            continue
        cur_price = int(sl.get("price", 0) or 0)
        total_qty = int(sl.get("total_qty", 0) or 0)
        qty_sold = int(sl.get("qty_sold", 0) or 0)
        qty_rem = max(0, total_qty - qty_sold)
        name = str(sl.get("item_name") or sl.get("name") or f"Item #{iid}")

        q_lat = latest.get(iid) or latest.get(str(iid)) or {}
        q_h1 = h1.get(iid) or h1.get(str(iid)) or {}
        m_high = int(q_lat.get("high") or q_h1.get("avgHighPrice") or 0)
        m_low = int(q_lat.get("low") or q_h1.get("avgLowPrice") or 0)
        if m_high <= 0 and m_low <= 0:
            continue
        if m_high <= 0:
            m_high = m_low
        if m_low <= 0:
            m_low = m_high

        if st == "BUYING" and cur_price < m_high:
            suggested = max(m_high, int(round(m_high * (1.0 + pct / 100.0))))
            if pct > 0 and suggested <= m_high:
                suggested = m_high + 1
            delta = suggested - cur_price
            stale_offers.append(
                {
                    "slot": int(sl.get("slot", 0) or 0),
                    "state": st,
                    "item_id": iid,
                    "item_name": name,
                    "qty_remaining": qty_rem,
                    "current_price": cur_price,
                    "market_high": m_high,
                    "market_low": m_low,
                    "suggested_price": suggested,
                    "delta_gp": delta,
                    "reason": f"Bid {cur_price:,}gp is below instant-buy {m_high:,}gp (+{pct}% -> {suggested:,}gp)",
                    "abort_box": _norm_box(sl.get("slot_box")),
                }
            )
        elif st == "SELLING" and cur_price > m_low:
            suggested = max(1, min(m_low, int(round(m_low * (1.0 - pct / 100.0)))))
            if pct > 0 and suggested >= m_low and m_low > 1:
                suggested = m_low - 1
            delta = suggested - cur_price
            stale_offers.append(
                {
                    "slot": int(sl.get("slot", 0) or 0),
                    "state": st,
                    "item_id": iid,
                    "item_name": name,
                    "qty_remaining": qty_rem,
                    "current_price": cur_price,
                    "market_high": m_high,
                    "market_low": m_low,
                    "suggested_price": suggested,
                    "delta_gp": delta,
                    "reason": f"Ask {cur_price:,}gp is above instant-sell {m_low:,}gp (-{pct}% -> {suggested:,}gp)",
                    "abort_box": _norm_box(sl.get("slot_box")),
                }
            )

    return {
        "schema": "osrs-terminal.ge_reprice.v1",
        "status": "reprice_needed" if stale_offers else "all_competitive",
        "bump_pct": pct,
        "active_offers": active_offers,
        "stale_count": len(stale_offers),
        "stale_offers": stale_offers,
        "ge_open": bool(ge_state.get("open", False)),
    }
