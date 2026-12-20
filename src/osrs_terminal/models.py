"""Shared data models, collision bitflags, and Gielinor landmarks for osrs-terminal."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

# Canonical 32-bit OSRS tile collision bitflags
COL_WALL_NW = 1 << 0
COL_WALL_N = 1 << 1
COL_WALL_NE = 1 << 2
COL_WALL_E = 1 << 3
COL_WALL_SE = 1 << 4
COL_WALL_S = 1 << 5
COL_WALL_SW = 1 << 6
COL_WALL_W = 1 << 7
COL_LOC = 1 << 8
COL_VIS_LOC = 1 << 17
COL_GROUND_DECOR = 1 << 18
COL_BLOCK_ACTOR = 1 << 19
COL_ROOF = 1 << 20
COL_FLOOR = 1 << 21
COL_BLOCK_ALL = 1 << 24

COL_WALK_WALLS = 0xFF
COL_SQ_BLOCKED = COL_LOC | COL_GROUND_DECOR | COL_FLOOR | COL_BLOCK_ALL

COLLISION_FLAG_BITS: tuple[tuple[int, str], ...] = (
    (1 << 0, "W_NW"),
    (1 << 1, "W_N"),
    (1 << 2, "W_NE"),
    (1 << 3, "W_E"),
    (1 << 4, "W_SE"),
    (1 << 5, "W_S"),
    (1 << 6, "W_SW"),
    (1 << 7, "W_W"),
    (1 << 8, "LOC"),
    (1 << 9, "V_NW"),
    (1 << 10, "V_N"),
    (1 << 11, "V_NE"),
    (1 << 12, "V_E"),
    (1 << 13, "V_SE"),
    (1 << 14, "V_S"),
    (1 << 15, "V_SW"),
    (1 << 16, "V_W"),
    (1 << 17, "VIS_LOC"),
    (1 << 18, "GROUND_DECOR"),
    (1 << 19, "BLOCK_ACTOR"),
    (1 << 20, "ROOF"),
    (1 << 21, "FLOOR"),
    (1 << 24, "BLOCK_ALL"),
    (1 << 25, "NPCS_OR_PLAYERS"),
)

# Canonical named landmarks: name -> (x, y, plane)
LANDMARKS: dict[str, tuple[int, int, int]] = {
    "lumbridge": (3222, 3218, 0),
    "varrock": (3213, 3424, 0),
    "grand_exchange": (3165, 3487, 0),
    "falador": (2965, 3378, 0),
    "draynor": (3093, 3244, 0),
    "alkharid": (3293, 3174, 0),
    "al_kharid": (3293, 3174, 0),
    "edgeville": (3087, 3496, 0),
    "wizards_tower": (3109, 3164, 0),
    # Additional helpful aliases / hubs
    "ge": (3165, 3487, 0),
    "lumbridge_castle": (3221, 3218, 0),
    "lumbridge_bank": (3208, 3220, 2),
    "varrock_west_bank": (3185, 3436, 0),
    "varrock_east_bank": (3253, 3420, 0),
    "draynor_bank": (3092, 3245, 0),
    "falador_west_bank": (2946, 3368, 0),
    "falador_east_bank": (3013, 3355, 0),
    "edgeville_bank": (3094, 3491, 0),
    "port_sarim": (3023, 3208, 0),
    "barbarian_village": (3082, 3420, 0),
    "rimmington": (2957, 3214, 0),
    "camelot": (2757, 3477, 0),
    "seers_village": (2725, 3485, 0),
    "catherby": (2809, 3439, 0),
    "ardougne": (2662, 3305, 0),
    "yanille": (2606, 3093, 0),
    "burthorpe": (2899, 3544, 0),
    "canifis": (3495, 3488, 0),
    "karamja": (2918, 3176, 0),
    "ferox_enclave": (3135, 3629, 0),
}

# Bounding boxes for readable area labels when regions.area_label is blank:
# (min_x, max_x, min_y, max_y, plane_or_None, label)
KNOWN_AREA_BOUNDS: tuple[tuple[int, int, int, int, int | None, str], ...] = (
    (3202, 3226, 3206, 3230, 0, "Lumbridge Castle"),
    (3202, 3226, 3206, 3230, 1, "Lumbridge Castle (2nd Floor)"),
    (3202, 3226, 3206, 3230, 2, "Lumbridge Castle Bank (3rd Floor)"),
    (3180, 3264, 3190, 3270, None, "Lumbridge"),
    (3150, 3180, 3474, 3505, None, "Grand Exchange"),
    (3170, 3290, 3380, 3505, None, "Varrock"),
    (3075, 3115, 3475, 3520, None, "Edgeville"),
    (3065, 3105, 3405, 3445, None, "Barbarian Village"),
    (2935, 3035, 3325, 3405, None, "Falador"),
    (3070, 3125, 3225, 3285, None, "Draynor Village"),
    (3095, 3125, 3150, 3180, None, "Wizards' Tower"),
    (3265, 3330, 3140, 3235, None, "Al Kharid"),
    (3005, 3060, 3185, 3255, None, "Port Sarim"),
    (2930, 2985, 3195, 3235, None, "Rimmington"),
    (2740, 2785, 3460, 3515, None, "Camelot"),
    (2695, 2745, 3460, 3510, None, "Seers' Village"),
    (2790, 2855, 3425, 3465, None, "Catherby"),
    (2595, 2690, 3260, 3340, None, "Ardougne"),
    (2525, 2625, 3070, 3120, None, "Yanille"),
    (2870, 2935, 3520, 3580, None, "Burthorpe"),
    (3470, 3520, 3465, 3515, None, "Canifis"),
    (3120, 3160, 3615, 3650, None, "Ferox Enclave"),
)

# Canonical OSRS skill names (and common WikiSync abbreviations)
SKILL_ABBREV_MAP: dict[str, str] = {
    "atk": "Attack",
    "attack": "Attack",
    "def": "Defence",
    "defence": "Defence",
    "defense": "Defence",
    "str": "Strength",
    "strength": "Strength",
    "hp": "Hitpoints",
    "hitpoints": "Hitpoints",
    "ranged": "Ranged",
    "range": "Ranged",
    "prayer": "Prayer",
    "pray": "Prayer",
    "magic": "Magic",
    "mage": "Magic",
    "cooking": "Cooking",
    "cook": "Cooking",
    "woodcutting": "Woodcutting",
    "wc": "Woodcutting",
    "fletching": "Fletching",
    "fletch": "Fletching",
    "fishing": "Fishing",
    "fish": "Fishing",
    "firemaking": "Firemaking",
    "fm": "Firemaking",
    "crafting": "Crafting",
    "craft": "Crafting",
    "smithing": "Smithing",
    "smith": "Smithing",
    "mining": "Mining",
    "mine": "Mining",
    "herblore": "Herblore",
    "herb": "Herblore",
    "agility": "Agility",
    "agil": "Agility",
    "thieving": "Thieving",
    "thiev": "Thieving",
    "slayer": "Slayer",
    "slay": "Slayer",
    "farming": "Farming",
    "farm": "Farming",
    "runecraft": "Runecraft",
    "runecrafting": "Runecraft",
    "rc": "Runecraft",
    "hunter": "Hunter",
    "hunt": "Hunter",
    "construction": "Construction",
    "con": "Construction",
    "sailing": "Sailing",
}


def decode_collision_flags(flags: int) -> list[str]:
    """Decode a 32-bit OSRS collision mask into human-readable flag names."""
    mask = int(flags)
    return [name for bit, name in COLLISION_FLAG_BITS if (mask & bit) != 0]


def resolve_area_label(x: int, y: int, plane: int = 0, atlas_label: str = "") -> str:
    """Resolve a human-readable Gielinor area label for a world coordinate."""
    if atlas_label and atlas_label.strip():
        return atlas_label.strip()
    if x == 0 and y == 0:
        return "Unknown"
    for min_x, max_x, min_y, max_y, req_plane, label in KNOWN_AREA_BOUNDS:
        if min_x <= x <= max_x and min_y <= y <= max_y:
            if req_plane is None or req_plane == plane:
                return label
    # Check nearest primary landmark within 96 tiles
    best_name = ""
    best_dist = 97
    primary = (
        ("Lumbridge", (3222, 3218)),
        ("Varrock", (3213, 3424)),
        ("Grand Exchange", (3165, 3487)),
        ("Falador", (2965, 3378)),
        ("Draynor Village", (3093, 3244)),
        ("Al Kharid", (3293, 3174)),
        ("Edgeville", (3087, 3496)),
        ("Wizards' Tower", (3109, 3164)),
    )
    for label, (lx, ly) in primary:
        d = max(abs(x - lx), abs(y - ly))
        if d < best_dist:
            best_dist = d
            best_name = label
    if best_name:
        return f"Near {best_name}"
    rx, rz = x >> 6, y >> 6
    rid = (rx << 8) | rz
    return f"Region {rid} ({rx}_{rz})"


def _default_player() -> dict[str, Any]:
    return {
        "x": 0,
        "y": 0,
        "plane": 0,
        "hp": 0,
        "max_hp": 0,
        "prayer": 0,
        "max_prayer": 0,
        "run_energy": 0,
        "interacting": None,
    }


def _default_menu() -> dict[str, Any]:
    return {
        "open": False,
        "box": None,
        "first_action": None,
        "entries": [],
    }


def _default_dialogue() -> dict[str, Any]:
    return {
        "open": False,
        "speaker": None,
        "text": None,
        "options": [],
    }


def _default_window() -> dict[str, Any]:
    return {
        "canvas_size": None,
        "viewport": None,
        "origin": None,
        "focus_owner": None,
        "camera_yaw_pitch": None,
    }


def _default_input_prompt() -> dict[str, Any]:
    return {
        "open": False,
        "input_type": 0,
        "title": "",
        "value": "",
    }


def _default_combat() -> dict[str, Any]:
    return {
        "in_combat": False,
        "attackers": [],
        "recent_hitsplats": [],
    }


def compute_inventory_meta(inventory: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Compute canonical 28-slot OSRS inventory occupancy metadata."""
    used = sum(
        1
        for item in (inventory or [])
        if isinstance(item, dict) and int(item.get("id", 0) or 0) > 0 and int(item.get("qty", 1) or 0) > 0
    )
    used = min(28, max(0, used))
    free = max(0, 28 - used)
    return {
        "used_slots": used,
        "free_slots": free,
        "is_full": free == 0,
        "is_empty": used == 0,
    }


def _default_inventory_meta() -> dict[str, Any]:
    return {
        "used_slots": 0,
        "free_slots": 28,
        "is_full": False,
        "is_empty": True,
    }


def _default_makex() -> dict[str, Any]:
    return {
        "open": False,
        "title": "",
        "items": [],
    }


@dataclass
class WorldSnapshot:
    """Shared world state snapshot returned by LiveBackend.snapshot()."""

    source: str = "mock"  # "rpc" | "live-trace" | "mock"
    connected: bool = False
    logged_in: bool = False
    stale_ms: int | None = None
    tick: int = 0
    world: int | None = None
    area_label: str = "Unknown"
    player: dict[str, Any] = field(default_factory=_default_player)
    skills: dict[str, dict[str, Any]] = field(default_factory=dict)
    inventory: list[dict[str, Any]] = field(default_factory=list)
    equipment: list[dict[str, Any]] = field(default_factory=list)
    ge_offers: list[dict[str, Any]] = field(default_factory=list)
    npcs: list[dict[str, Any]] = field(default_factory=list)
    objects: list[dict[str, Any]] = field(default_factory=list)
    ground_items: list[dict[str, Any]] = field(default_factory=list)
    menu: dict[str, Any] = field(default_factory=_default_menu)
    dialogue: dict[str, Any] = field(default_factory=_default_dialogue)
    window: dict[str, Any] = field(default_factory=_default_window)
    recent_events: list[str] = field(default_factory=list)
    # v0.2 additive fields
    client_pointer: list[int] | None = None
    last_selection: dict[str, Any] | None = None
    input_prompt: dict[str, Any] = field(default_factory=_default_input_prompt)
    recent_chat: list[dict[str, Any]] = field(default_factory=list)
    dismissible_npcs: list[dict[str, Any]] = field(default_factory=list)
    combat: dict[str, Any] = field(default_factory=_default_combat)
    # v0.3.0 additive fields
    inventory_meta: dict[str, Any] = field(default_factory=_default_inventory_meta)
    active_tab: int | None = None
    tabs: dict[str, Any] = field(default_factory=dict)
    recent_xp_drops: list[dict[str, Any]] = field(default_factory=list)
    # v0.3.1 additive fields
    makex: dict[str, Any] = field(default_factory=_default_makex)
    # v0.3.2 additive fields
    recent_varbit_diffs: list[dict[str, Any]] = field(default_factory=list)
    # v0.3.6 additive fields
    ui_modals: dict[str, Any] = field(default_factory=dict)
    # Charter v13.10 additive fields
    safe_poh: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary copy of this snapshot."""
        return copy.deepcopy(
            {
                "source": self.source,
                "connected": self.connected,
                "logged_in": self.logged_in,
                "stale_ms": self.stale_ms,
                "tick": self.tick,
                "world": self.world,
                "area_label": self.area_label,
                "player": self.player,
                "skills": self.skills,
                "inventory": self.inventory,
                "equipment": self.equipment,
                "ge_offers": self.ge_offers,
                "npcs": self.npcs,
                "objects": self.objects,
                "ground_items": self.ground_items,
                "menu": self.menu,
                "dialogue": self.dialogue,
                "window": self.window,
                "recent_events": self.recent_events,
                "client_pointer": self.client_pointer,
                "last_selection": self.last_selection,
                "input_prompt": self.input_prompt,
                "recent_chat": self.recent_chat,
                "dismissible_npcs": self.dismissible_npcs,
                "combat": self.combat,
                "inventory_meta": self.inventory_meta,
                "active_tab": self.active_tab,
                "tabs": self.tabs,
                "recent_xp_drops": self.recent_xp_drops,
                "makex": self.makex,
                "recent_varbit_diffs": self.recent_varbit_diffs,
                "ui_modals": self.ui_modals,
                "safe_poh": bool(self.safe_poh),
            }
        )


def _default_fairy_ring_dials() -> dict[str, dict[str, Any]]:
    return {
        "left": {"varbit": 3985, "raw": 0, "letter": "A", "cw_box": None, "ccw_box": None},
        "middle": {"varbit": 3986, "raw": 0, "letter": "I", "cw_box": None, "ccw_box": None},
        "right": {"varbit": 3987, "raw": 0, "letter": "P", "cw_box": None, "ccw_box": None},
    }


@dataclass
class FairyRingState:
    """Fairy Ring dial + travel log UI state (Widgets 398 & 381, varbits 3985..3987)."""

    open: bool = False
    current_code: str = "AIP"
    dials: dict[str, dict[str, Any]] = field(default_factory=_default_fairy_ring_dials)
    confirm_box: list[int] | None = None
    travel_log_open: bool = False
    travel_log_entries: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "FairyRingState":
        d = raw if isinstance(raw, dict) else {}
        dials = _default_fairy_ring_dials()
        raw_dials = d.get("dials") if isinstance(d.get("dials"), dict) else {}
        for k in ("left", "middle", "right"):
            if isinstance(raw_dials.get(k), dict):
                dials[k] = {**dials[k], **dict(raw_dials[k])}
        return cls(
            open=bool(d.get("open", False)),
            current_code=str(d.get("current_code") or "AIP"),
            dials=dials,
            confirm_box=list(d["confirm_box"]) if isinstance(d.get("confirm_box"), (list, tuple)) else None,
            travel_log_open=bool(d.get("travel_log_open", False)),
            travel_log_entries=[dict(e) for e in (d.get("travel_log_entries") or []) if isinstance(e, dict)],
        )

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(
            {
                "open": self.open,
                "current_code": self.current_code,
                "dials": self.dials,
                "confirm_box": self.confirm_box,
                "travel_log_open": self.travel_log_open,
                "travel_log_entries": self.travel_log_entries,
            }
        )


@dataclass
class SpiritTreeState:
    """Spirit Tree / Adventure Log UI state (Widget 187)."""

    open: bool = False
    title: str = ""
    options: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "SpiritTreeState":
        d = raw if isinstance(raw, dict) else {}
        return cls(
            open=bool(d.get("open", False)),
            title=str(d.get("title") or ""),
            options=[dict(o) for o in (d.get("options") or []) if isinstance(o, dict)],
        )

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy({"open": self.open, "title": self.title, "options": self.options})


@dataclass
class GliderState:
    """Gnome Glider map UI state (Widget 138)."""

    open: bool = False
    destinations: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "GliderState":
        d = raw if isinstance(raw, dict) else {}
        return cls(
            open=bool(d.get("open", False)),
            destinations=[dict(x) for x in (d.get("destinations") or []) if isinstance(x, dict)],
        )

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy({"open": self.open, "destinations": self.destinations})


@dataclass
class CharterState:
    """Charter Ship destination map UI state (Widget 72)."""

    open: bool = False
    destinations: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "CharterState":
        d = raw if isinstance(raw, dict) else {}
        return cls(
            open=bool(d.get("open", False)),
            destinations=[dict(x) for x in (d.get("destinations") or []) if isinstance(x, dict)],
        )

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy({"open": self.open, "destinations": self.destinations})


@dataclass
class MinigameTabState:
    """Minigame Group Finder / Teleport tab state (Widgets 76 / 707)."""

    open: bool = False
    selected_activity: str = ""
    dropdown_box: list[int] | None = None
    teleport_box: list[int] | None = None
    cooldown_s: int = 0
    activities: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "MinigameTabState":
        d = raw if isinstance(raw, dict) else {}
        return cls(
            open=bool(d.get("open", False)),
            selected_activity=str(d.get("selected_activity") or ""),
            dropdown_box=list(d["dropdown_box"]) if isinstance(d.get("dropdown_box"), (list, tuple)) else None,
            teleport_box=list(d["teleport_box"]) if isinstance(d.get("teleport_box"), (list, tuple)) else None,
            cooldown_s=int(d.get("cooldown_s", 0) or 0),
            activities=[dict(a) for a in (d.get("activities") or []) if isinstance(a, dict)],
        )

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(
            {
                "open": self.open,
                "selected_activity": self.selected_activity,
                "dropdown_box": self.dropdown_box,
                "teleport_box": self.teleport_box,
                "cooldown_s": self.cooldown_s,
                "activities": self.activities,
            }
        )


@dataclass
class TravelUiState:
    """Unified Quest Travel UI payload returned by GET /v1/travel-ui (v0.3.7 + v0.3.9 minigame_tab)."""

    schema: str = "osrs-terminal.rpc.v1"
    source: str = "mock"
    ts_ms: int = 0
    tick: int = 0
    logged_in: bool = False
    active_ui: str = "none"  # "fairy_ring" | "spirit_tree" | "glider" | "charter" | "minigame_tab" | "none"
    fairy_ring: FairyRingState = field(default_factory=FairyRingState)
    spirit_tree: SpiritTreeState = field(default_factory=SpiritTreeState)
    glider: GliderState = field(default_factory=GliderState)
    charter: CharterState = field(default_factory=CharterState)
    minigame_tab: MinigameTabState = field(default_factory=MinigameTabState)

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None, *, source: str = "rpc") -> "TravelUiState":
        d = raw if isinstance(raw, dict) else {}
        fr = FairyRingState.from_dict(d.get("fairy_ring"))
        st = SpiritTreeState.from_dict(d.get("spirit_tree"))
        gl = GliderState.from_dict(d.get("glider"))
        ch = CharterState.from_dict(d.get("charter"))
        mg = MinigameTabState.from_dict(d.get("minigame_tab"))
        active = str(d.get("active_ui") or "none").strip().lower()
        if active not in ("fairy_ring", "spirit_tree", "glider", "charter", "minigame_tab", "none"):
            active = "none"
        if active == "none":
            if fr.open:
                active = "fairy_ring"
            elif st.open:
                active = "spirit_tree"
            elif gl.open:
                active = "glider"
            elif ch.open:
                active = "charter"
            elif mg.open:
                active = "minigame_tab"
        return cls(
            schema=str(d.get("schema") or "osrs-terminal.rpc.v1"),
            source=str(d.get("source") or source),
            ts_ms=int(d.get("ts_ms", 0) or 0),
            tick=int(d.get("tick", 0) or 0),
            logged_in=bool(d.get("logged_in", False)),
            active_ui=active,
            fairy_ring=fr,
            spirit_tree=st,
            glider=gl,
            charter=ch,
            minigame_tab=mg,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "source": self.source,
            "ts_ms": self.ts_ms,
            "tick": self.tick,
            "logged_in": self.logged_in,
            "active_ui": self.active_ui,
            "fairy_ring": self.fairy_ring.to_dict(),
            "spirit_tree": self.spirit_tree.to_dict(),
            "glider": self.glider.to_dict(),
            "charter": self.charter.to_dict(),
            "minigame_tab": self.minigame_tab.to_dict(),
        }
