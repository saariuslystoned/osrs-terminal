"""osrs-terminal: Read-only Python 3.12 stdlib backend for live OSRS / RuneLite."""

from __future__ import annotations

from .alpha_scout import run_alpha_scan
from .atlas_adapter import AtlasAdapter
from .backend import LiveBackend
from .clue import parse_clue_text, plan_clue_step, solve_sliding_puzzle_5x5
from .combat import plan_combat_step, plan_loot_step, plan_prayer_step, plan_spell_step
from .diaries import (
    REGION_ALIASES,
    TIER_ORDER,
    collect_diary_var_ids,
    evaluate_diaries,
    format_diaries,
    load_diary_catalog,
    normalize_diary_region,
    normalize_diary_tier,
)
from .dialogue import QUEST_DIALOGUE_PRESETS, DialogueCache, plan_dialogue_step
from .farming import (
    BIRDHOUSE_TIERS,
    decode_birdhouse_varp,
    decode_farming_patch_raw,
    plan_birdhouse_next,
    plan_farm_next,
)
from .live_bridge import TraceTailer, WikiSyncClient, classify_locked_door_chat, sanitize_wikisync_payload
from .models import (
    COLLISION_FLAG_BITS,
    COL_BLOCK_ALL,
    COL_FLOOR,
    COL_GROUND_DECOR,
    COL_LOC,
    COL_SQ_BLOCKED,
    COL_WALK_WALLS,
    CharterState,
    FairyRingState,
    GliderState,
    LANDMARKS,
    MinigameTabState,
    SpiritTreeState,
    TravelUiState,
    WorldSnapshot,
    compute_inventory_meta,
    decode_collision_flags,
    resolve_area_label,
)
from .poh import plan_poh_step, plan_ui_modal_step
from .portal_nexus import PORTAL_NEXUS_DESTINATIONS, portal_nexus_next, resolve_portal_nexus_destination
from .quest_guide import QUEST_REGISTRY, resolve_quest_guide
from .rpc_client import RpcClient, RuneLiteRpcClient
from .scorecard import (
    NpcEncounterTracker,
    ScorecardTracker,
    load_trace_frames,
    replay_npc_targeting,
    run_scorecard,
)
from .shop import plan_shop_step
from .skilling import plan_inventory_op, plan_object_interact
from .teleport import TRAVEL_HUBS, plan_ge_reprice, plan_teleport_route
from .trading import (
    GeBuyLimitTracker,
    plan_bank_batch,
    plan_bank_step,
    plan_ge_batch,
    plan_ge_step,
    plan_makex_step,
    suggest_ge_reprice_bump,
)
from .transcript import DiffTranscriptRecorder, format_diff_line, record_transcript
from .travel_ui import (
    FAIRY_RING_CODES,
    FAIRY_RING_WHEELS,
    decode_fairy_ring_code,
    decode_fairy_ring_dial,
    plan_travel_ui_step,
)

__version__ = "0.3.12"

__all__ = [
    "AtlasAdapter",
    "BIRDHOUSE_TIERS",
    "COLLISION_FLAG_BITS",
    "COL_BLOCK_ALL",
    "COL_FLOOR",
    "COL_GROUND_DECOR",
    "COL_LOC",
    "COL_SQ_BLOCKED",
    "COL_WALK_WALLS",
    "CharterState",
    "DialogueCache",
    "DiffTranscriptRecorder",
    "FAIRY_RING_CODES",
    "FAIRY_RING_WHEELS",
    "FairyRingState",
    "GeBuyLimitTracker",
    "GliderState",
    "LANDMARKS",
    "LiveBackend",
    "MinigameTabState",
    "NpcEncounterTracker",
    "QUEST_DIALOGUE_PRESETS",
    "QUEST_REGISTRY",
    "REGION_ALIASES",
    "RpcClient",
    "RuneLiteRpcClient",
    "ScorecardTracker",
    "SpiritTreeState",
    "TIER_ORDER",
    "TRAVEL_HUBS",
    "TraceTailer",
    "TravelUiState",
    "WikiSyncClient",
    "WorldSnapshot",
    "__version__",
    "classify_locked_door_chat",
    "collect_diary_var_ids",
    "compute_inventory_meta",
    "decode_birdhouse_varp",
    "decode_collision_flags",
    "decode_fairy_ring_code",
    "decode_fairy_ring_dial",
    "decode_farming_patch_raw",
    "evaluate_diaries",
    "format_diaries",
    "format_diff_line",
    "load_diary_catalog",
    "load_trace_frames",
    "normalize_diary_region",
    "normalize_diary_tier",
    "parse_clue_text",
    "plan_bank_batch",
    "plan_bank_step",
    "plan_birdhouse_next",
    "plan_clue_step",
    "plan_combat_step",
    "plan_dialogue_step",
    "plan_farm_next",
    "plan_ge_batch",
    "plan_ge_reprice",
    "plan_ge_step",
    "plan_inventory_op",
    "plan_loot_step",
    "plan_makex_step",
    "plan_object_interact",
    "plan_poh_step",
    "PORTAL_NEXUS_DESTINATIONS",
    "portal_nexus_next",
    "plan_prayer_step",
    "plan_shop_step",
    "plan_spell_step",
    "plan_teleport_route",
    "plan_travel_ui_step",
    "plan_ui_modal_step",
    "record_transcript",
    "replay_npc_targeting",
    "resolve_area_label",
    "resolve_quest_guide",
    "resolve_portal_nexus_destination",
    "run_alpha_scan",
    "run_scorecard",
    "sanitize_wikisync_payload",
    "solve_sliding_puzzle_5x5",
    "suggest_ge_reprice_bump",
]
