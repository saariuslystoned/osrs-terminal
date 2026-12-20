"""JSON-RPC 2.0 MCP stdio server (`osrs_terminal.mcp_server`).

Exposes read-only OSRS terminal observation, SSE wait, micro-endpoints, Atlas,
route, GE price, and Watcher scorecard tools using MCP protocol version
`2024-11-05` with Python 3.12 stdlib only.
"""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from .tui import (
    ALPHA_CATEGORIES,
    _extract_xy_plane,
    invoke_alpha_scan,
    invoke_clue_next,
    invoke_clue_state,
    invoke_farm_next,
    invoke_farming_state,
    invoke_npc_replay,
    invoke_record_transcript,
    invoke_scorecard,
    invoke_shop_next,
    invoke_shop_state,
    invoke_travel_ui,
    invoke_travel_ui_next,
    normalize_bank_batch_items,
    normalize_ge_batch_items,
    parse_tile_arg,
    parse_tiles_list,
    render_frame,
    snapshot_to_dict,
)

MCP_SERVER_NAME = "osrs-terminal-mcp"
MCP_SERVER_VERSION = "0.3.12"
MCP_PROTOCOL_VERSION = "2024-11-05"

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "osrs_health",
        "description": "Check live RuneLite/trace/mock backend health, active source, staleness, and Atlas/WikiSync readiness.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_state",
        "description": "Get structured WorldSnapshot (compact by default to avoid scenery bloat; optionally filter to specific top-level fields).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "compact": {"type": "boolean", "default": True},
                "fields": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "osrs_look",
        "description": "Render a compact text minimap and live HUD status frame around the player.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "radius_x": {"type": "integer", "minimum": 4, "maximum": 32, "default": 14},
                "radius_y": {"type": "integer", "minimum": 3, "maximum": 24, "default": 7},
                "color": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "osrs_entities",
        "description": "List nearby NPCs, world objects, and ground items (actionable-only by default, with optional substring name and tile filters).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "radius": {"type": "integer", "minimum": 1, "maximum": 64, "default": 20},
                "name": {"type": "string"},
                "actionable": {"type": "boolean", "default": True},
                "tile": {
                    "description": "Optional filter tile 'X,Y,P' or [x, y, p].",
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 3},
                    ],
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 256, "default": 64},
            },
        },
    },
    {
        "name": "osrs_wait",
        "description": "Wait via SSE/poll until any predicate matches (tile_within=X,Y,P,R, dest_remaining<=K, plane_changed, plane=N, dialogue, dialogue_advance, menu, chat=<substr>, inv_delta, inv_full, inv_empty, idle_ticks=N, xp_drop[=<skill>], varbit_change[=<id>], bank_open, bank_closed, ge_open, ge_filled, makex_open, makex_closed, cutscene_end, poh_open, quest_scroll_open, selection, combat, dismissible, obstacle, stationary_ticks=N, tick=+N).",
        "inputSchema": {
            "type": "object",
            "required": ["predicates"],
            "properties": {
                "predicates": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                    "minItems": 1,
                },
                "timeout_s": {"type": "number", "minimum": 0.1, "maximum": 120.0, "default": 15.0},
                "poll_interval_ms": {"type": "integer", "minimum": 25, "maximum": 5000, "default": 200},
            },
        },
    },
    {
        "name": "osrs_project_tiles",
        "description": "Project 1..32 world tiles into exact live RuneLite minimap and canvas viewport coordinates.",
        "inputSchema": {
            "type": "object",
            "required": ["tiles"],
            "properties": {
                "tiles": {
                    "description": "List of tiles as 'x,y', 'x,y,p', [x, y], or [x, y, p] (1..32 items).",
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 32,
                    "items": {
                        "oneOf": [
                            {"type": "string", "minLength": 3},
                            {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 3},
                        ]
                    },
                },
            },
        },
    },
    {
        "name": "osrs_next_hop",
        "description": "Continuous-movement read-only hop planner: checks combat/dismissible interrupts, obstacles, pre-arrival dest_remaining lead, and projects the next waypoint.",
        "inputSchema": {
            "type": "object",
            "required": ["dest"],
            "properties": {
                "dest": {
                    "description": "Destination landmark name or [x, y] / [x, y, plane] coordinates.",
                    "oneOf": [
                        {"type": "string", "minLength": 1},
                        {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 3},
                    ],
                },
                "lead_tiles": {"type": "integer", "minimum": 0, "maximum": 32, "default": 5},
                "hop_tiles": {"type": "integer", "minimum": 1, "maximum": 32, "default": 12},
                "arrive_radius": {"type": "integer", "minimum": 0, "maximum": 16, "default": 2},
            },
        },
    },
    {
        "name": "osrs_player",
        "description": "Fast scoped read of current player tile, vitals, animation, interacting target, destination, and combat state.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_dialogue",
        "description": "Fast scoped read of active NPC/quest dialogue and chatbox input prompt (e.g. Withdraw-X).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_dialogue_next",
        "description": "Plan the next fast-skip dialogue step (press_space continue, preset/choice match, wait_tick on please_wait, ask_llm, or done).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "choices": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                },
                "preset": {"type": "string"},
                "cache_path": {"type": "string"},
            },
        },
    },
    {
        "name": "osrs_menu",
        "description": "Fast scoped read of current right-click menu state, top entry, and entry row boxes.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_inventory",
        "description": "Fast scoped read of live inventory slots, item actions, slot hitboxes, free-slot metadata, and active UI tab.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_inv_next",
        "description": "Read-only planner for inventory item ops (drop, drop_all with keep filter, eat, drink, equip, use, use_on, open, bury, find) returning slot hitboxes or switch_tab hint.",
        "inputSchema": {
            "type": "object",
            "required": ["op"],
            "properties": {
                "op": {
                    "type": "string",
                    "enum": ["drop", "drop_all", "eat", "drink", "equip", "use", "use_on", "use_on_batch", "open", "bury", "find"],
                },
                "item": {"type": "string"},
                "target_item": {"type": "string"},
                "keep": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "osrs_object_next",
        "description": "Read-only planner for world-object skilling interactions (trees, rocks, obstacles, altars) checking combat/dismissible interrupts, full inventory, idle/animation busy state, and hull aim points.",
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {"type": "string", "minLength": 1},
                "action": {"type": "string"},
                "stop_when_full": {"type": "boolean", "default": True},
                "max_distance": {"type": "integer", "minimum": 1, "maximum": 48, "default": 16},
            },
        },
    },
    {
        "name": "osrs_varbits",
        "description": "Read one or more live OSRS varbit values by integer ID.",
        "inputSchema": {
            "type": "object",
            "required": ["ids"],
            "properties": {
                "ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 1,
                },
            },
        },
    },
    {
        "name": "osrs_varbit_diffs",
        "description": "Read recent live varbit/varp state diffs since a game tick for quest/minigame progression tracking.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "since_tick": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
        },
    },
    {
        "name": "osrs_record_transcript",
        "description": "Record a compact RSProx-style diff-only per-tick transcript (0 bytes on idle ticks) with optional .log/.jsonl export.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "duration_s": {"type": "number", "minimum": 0.1, "maximum": 300.0, "default": 30.0},
                "poll_interval_ms": {"type": "integer", "minimum": 50, "maximum": 5000, "default": 600},
                "out_log": {"type": "string"},
                "out_jsonl": {"type": "string"},
            },
        },
    },
    {
        "name": "osrs_scorecard",
        "description": "Run a rolling Watcher anomaly scorecard over live telemetry (optionally benchmarking room-to-dialogue timing for a target NPC).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "duration_s": {"type": "number", "minimum": 0.1, "maximum": 300.0, "default": 10.0},
                "poll_interval_ms": {"type": "integer", "minimum": 50, "maximum": 5000, "default": 500},
                "out_jsonl": {"type": "string"},
                "replay_dir": {"type": "string"},
                "target_npc": {"type": "string"},
            },
        },
    },
    {
        "name": "osrs_replay_npc",
        "description": "Replay an osrs-terminal or npc-target JSONL trace file to measure room-to-dialogue timing, cancel/walk-only misses, and failure causes for a target NPC.",
        "inputSchema": {
            "type": "object",
            "required": ["trace_path", "target"],
            "properties": {
                "trace_path": {"type": "string", "minLength": 1},
                "target": {"type": "string", "minLength": 1},
                "radius": {"type": "integer", "minimum": 1, "maximum": 64, "default": 12},
                "max_lines": {"type": "integer", "minimum": 1, "maximum": 2000000, "default": 200000},
            },
        },
    },
    {
        "name": "osrs_nearest_poi",
        "description": "Find the nearest OSRS Atlas points of interest matching a query (e.g. 'bank', 'altar', 'furnace', 'anvil').",
        "inputSchema": {
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {"type": "string", "minLength": 1},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 5},
            },
        },
    },
    {
        "name": "osrs_search_atlas",
        "description": "Search the OSRS Atlas database for entities, POIs, items, NPCs, or areas.",
        "inputSchema": {
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {"type": "string", "minLength": 1},
                "kind": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
            },
        },
    },
    {
        "name": "osrs_inspect_tile",
        "description": "Inspect collision flags, region, area, and metadata for world tile (x, y, plane). Defaults to the player's current tile if omitted.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "plane": {"type": "integer", "minimum": 0, "maximum": 3},
            },
        },
    },
    {
        "name": "osrs_plan_route",
        "description": "Plan a route from the player's current position to a landmark name (e.g. 'varrock', 'grand_exchange') or coordinate tuple [x, y, plane].",
        "inputSchema": {
            "type": "object",
            "required": ["dest"],
            "properties": {
                "dest": {
                    "description": "Destination landmark name or [x, y] / [x, y, plane] coordinates.",
                    "oneOf": [
                        {"type": "string", "minLength": 1},
                        {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 3},
                    ],
                },
            },
        },
    },
    {
        "name": "osrs_ge_price",
        "description": "Look up Grand Exchange insta-buy/insta-sell prices for an item query.",
        "inputSchema": {
            "type": "object",
            "required": ["item"],
            "properties": {
                "item": {"type": "string", "minLength": 1},
                "offline": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "osrs_alpha_scan",
        "description": "Scan live or offline OSRS market opportunities: GE flips (after 2% tax), Bob Barter potion decanting arbitrage, GE set packing, High Alch, processing spreads, and Clue/Impling EV.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": list(ALPHA_CATEGORIES), "default": "all"},
                "budget_gp": {"type": "integer", "minimum": 0, "default": 15000000},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                "offline": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "osrs_ge",
        "description": "Fast scoped read of live Grand Exchange interface state (open, mode, all 8 slots + buy/sell boxes, setup controls, search results, coins).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_ge_next",
        "description": "Read-only state-machine planner for Grand Exchange steps (buy, sell, collect, abort, status) returning exact hitboxes and recommended waits.",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["buy", "sell", "collect", "abort", "status"]},
                "item": {"type": "string"},
                "qty": {"type": "integer", "minimum": 1, "default": 1},
                "price": {"type": "integer", "minimum": 1},
                "slot": {"type": "integer", "minimum": 0, "maximum": 7},
                "bump_pct": {"type": "integer", "default": 5},
                "to_bank": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "osrs_ge_batch",
        "description": "Read-only 8-slot Grand Exchange shopping-list batch planner driving offer placement, draft verification, wait_fills, and collect-to-bank.",
        "inputSchema": {
            "type": "object",
            "required": ["items"],
            "properties": {
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "oneOf": [
                            {"type": "string", "minLength": 3},
                            {
                                "type": "object",
                                "required": ["item", "qty"],
                                "properties": {
                                    "item": {"type": "string", "minLength": 1},
                                    "qty": {"type": "integer", "minimum": 1},
                                    "price": {"type": "integer", "minimum": 1},
                                    "action": {"type": "string", "enum": ["buy", "sell"], "default": "buy"},
                                },
                            },
                        ]
                    },
                },
                "to_bank": {"type": "boolean", "default": True},
                "default_bump_pct": {"type": "integer", "default": 10},
            },
        },
    },
    {
        "name": "osrs_bank",
        "description": "Fast scoped read of live Bank interface state (open, visible items + hitboxes, withdraw mode, noted toggle, deposit/search/close controls).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
            },
        },
    },
    {
        "name": "osrs_bank_next",
        "description": "Read-only planner for Bank steps (deposit_all, deposit_gear, withdraw with noted/quantity mode check, close).",
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"type": "string", "enum": ["deposit_all", "deposit_gear", "withdraw", "close"]},
                "item": {"type": "string"},
                "qty": {"type": "string", "default": "all"},
                "noted": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "osrs_makex",
        "description": "Fast scoped read of live Make-X / production interface (widget 270) items and hitboxes.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_makex_next",
        "description": "Read-only planner for Make-X item selection / Spacebar start step.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "item": {"type": "string"},
            },
        },
    },
    {
        "name": "osrs_spells",
        "description": "Fast scoped read of live spellbook, Magic level, spell hitboxes, and High/Low Alchemy cooldown.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_spell_next",
        "description": "Read-only planner for spell casts (High/Low Alchemy with zero-mouse-travel slot-11 alignment, teleports, tab switching, rune/level/cooldown checks).",
        "inputSchema": {
            "type": "object",
            "required": ["spell"],
            "properties": {
                "spell": {"type": "string", "minLength": 1},
                "target_item": {"type": "string"},
                "alch_slot": {"type": "integer", "minimum": 0, "maximum": 27, "default": 11},
            },
        },
    },
    {
        "name": "osrs_prayer",
        "description": "Fast scoped read of live Prayer points, quick-prayer orb state/box, active prayers, and prayer tab hitboxes.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_prayer_next",
        "description": "Read-only planner for toggling quick-prayers or named protection/boost prayers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pray": {"type": "string"},
                "quick": {"type": "boolean", "default": False},
                "enable": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "osrs_loot_next",
        "description": "Read-only GE-value-ranked ground item loot planner (prioritizing Mark of grace, Clue scrolls, Brimstone keys, and high-value drops).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "min_value_gp": {"type": "integer", "minimum": 0, "default": 500},
                "always_loot": {"type": "array", "items": {"type": "string"}},
                "max_distance": {"type": "integer", "minimum": 1, "maximum": 48, "default": 12},
                "live_prices": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "osrs_combat_next",
        "description": "Read-only survival-first combat planner (eat -> drink prayer -> overhead prayer -> special attack -> target NPC with hull aim points).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "eat_hp": {"type": "integer", "minimum": 1},
                "eat_pct": {"type": "number", "minimum": 0.05, "maximum": 0.99, "default": 0.55},
                "pray_below": {"type": "integer", "minimum": 0, "default": 15},
                "protect": {"type": "string", "enum": ["melee", "missiles", "magic"]},
                "spec_at": {"type": "integer", "minimum": 1, "maximum": 100},
                "max_distance": {"type": "integer", "minimum": 1, "maximum": 48, "default": 12},
            },
        },
    },
    {
        "name": "osrs_equipment",
        "description": "Fast scoped read of worn equipment slots, item names, teleport actions (Glory/Dueling/Wealth/Games), and slot hitboxes.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_teleport_next",
        "description": "Sub-ms multi-modal Dijkstra travel planner across live inventory/worn teleports (W330 House tab, Jewellery, Tabs, Spells, Chronicle, Quest networks) vs walking.",
        "inputSchema": {
            "type": "object",
            "required": ["dest"],
            "properties": {
                "dest": {
                    "description": "Destination hub name or [x, y] / [x, y, plane] coordinates.",
                    "oneOf": [
                        {"type": "string", "minLength": 1},
                        {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 3},
                    ],
                },
                "unlocked_networks": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                },
                "allow_home_tele": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "osrs_ge_reprice",
        "description": "Inspect active BUYING/SELLING Grand Exchange offers against Wiki prices and flag stale orders with suggested prices and abort boxes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "offline": {"type": "boolean", "default": False},
                "bump_pct": {"type": "integer", "default": 5},
            },
        },
    },
    {
        "name": "osrs_poh",
        "description": "Fast scoped read of W330 PoH House Advertisement Board (group 52), Portal Nexus (group 17), and Ornate Jewellery Box (group 590).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_poh_next",
        "description": "Read-only planner for W330 PoH host entry (Visit-Last or best Gilded Altar/Nexus/Pool host), Portal Nexus hotkeys, and Jewellery Box selections.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "prefer_visit_last": {"type": "boolean", "default": True},
                "require_altar": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "osrs_bank_batch",
        "description": "Read-only multi-item Bank loadout preset planner (deposit_first, Withdraw-X varbit 3960 reuse, noted support, auto-close on completion).",
        "inputSchema": {
            "type": "object",
            "required": ["items"],
            "properties": {
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "oneOf": [
                            {"type": "string", "minLength": 3},
                            {
                                "type": "object",
                                "required": ["item", "qty"],
                                "properties": {
                                    "item": {"type": "string", "minLength": 1},
                                    "qty": {
                                        "oneOf": [
                                            {"type": "integer", "minimum": 1},
                                            {"type": "string", "enum": ["all"]},
                                        ]
                                    },
                                    "noted": {"type": "boolean", "default": False},
                                },
                            },
                        ]
                    },
                },
                "deposit_first": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "osrs_modals",
        "description": "Fast scoped read of blocking UI modals: Cutscene (varbit 542), Quest Completed scroll (153), Welcome screen (378), and World Switcher (69).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "world": {"type": "integer", "minimum": 300, "maximum": 999},
            },
        },
    },
    {
        "name": "osrs_modal_next",
        "description": "Read-only planner for handling active UI modals (wait_cutscene -> close_quest_scroll -> click_play -> select_world -> clear).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target_world": {"type": "integer", "minimum": 300, "maximum": 999},
            },
        },
    },
    {
        "name": "osrs_travel_ui",
        "description": "Fast scoped read of Quest Travel UIs: Fairy Rings (398/381 + varbits 3985-3987), Spirit Trees (187), Gnome Gliders (138), Charter Ships (72), and Minigame Teleport Tab (76/707).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_travel_ui_next",
        "description": "Read-only planner for Quest Travel UIs: Fairy Ring travel-log click or minimal CW/CCW dial clicks + confirm, Spirit Tree hotkey/row, Gnome Glider, Charter Ship, and Minigame Teleport tab.",
        "inputSchema": {
            "type": "object",
            "required": ["target"],
            "properties": {
                "target": {"type": "string", "minLength": 1},
            },
        },
    },
    {
        "name": "osrs_farming",
        "description": "Fast scoped read of Farming patch varbits (4771..4775) and Fossil Island birdhouse varps (1626..1629).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_farm_next",
        "description": "Read-only planner for Farming patch harvesting/curing/planting or Fossil Island birdhouse runs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "birdhouses": {"type": "boolean", "default": False},
                "seed": {"type": "string"},
            },
        },
    },
    {
        "name": "osrs_shop",
        "description": "Fast scoped read of live NPC Shop interface (group 300: title, stock, slot hitboxes, buy mode).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_shop_next",
        "description": "Read-only planner for NPC Shop buy/sell steps (Buy-1/5/10/50, stock check, slot hitbox).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["buy", "sell"], "default": "buy"},
                "item": {"type": "string"},
                "qty": {"type": "integer", "minimum": 1, "default": 1},
            },
        },
    },
    {
        "name": "osrs_clue",
        "description": "Fast scoped read of Clue Scroll text (203), 5x5 Sliding Puzzle (306), and Clue Map (205).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "osrs_clue_next",
        "description": "Read-only planner for Clue Scroll steps and fast deterministic 5x5 sliding puzzle next-click solver.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def dispatch_mcp_tool(backend: Any, name: str, args: dict[str, Any]) -> Any:
    """Execute one MCP tool against `LiveBackend`."""
    if name == "osrs_health":
        return backend.health()

    if name == "osrs_state":
        compact = bool(args.get("compact", True))
        raw_fields = args.get("fields")
        fields: list[str] | None = None
        if isinstance(raw_fields, str):
            fields = [f.strip() for f in raw_fields.split(",") if f.strip()] or None
        elif isinstance(raw_fields, list):
            fields = [str(f).strip() for f in raw_fields if str(f).strip()] or None
        if fields:
            fn = getattr(backend, "snapshot_fields", None)
            if callable(fn):
                return dict(fn(fields=fields, compact=compact))
            full = snapshot_to_dict(backend.snapshot(compact=compact))
            return {k: full[k] for k in fields if k in full}
        try:
            return snapshot_to_dict(backend.snapshot(compact=compact))
        except TypeError:
            return snapshot_to_dict(backend.snapshot())

    if name == "osrs_look":
        rx = int(args.get("radius_x", 14))
        ry = int(args.get("radius_y", 7))
        color = bool(args.get("color", False))
        return render_frame(backend, radius_x=rx, radius_y=ry, color=color)

    if name == "osrs_entities":
        radius = int(args.get("radius", 20))
        raw_name = args.get("name")
        ent_name = str(raw_name) if (raw_name is not None and str(raw_name).strip() != "") else None
        actionable = bool(args.get("actionable", True))
        tile = parse_tile_arg(args.get("tile"))
        limit = int(args.get("limit", 64))
        return backend.entities(radius=radius, name=ent_name, actionable=actionable, tile=tile, limit=limit)

    if name == "osrs_wait":
        raw_preds = args.get("predicates", args.get("until"))
        if isinstance(raw_preds, str):
            predicates = [raw_preds] if raw_preds.strip() else []
        elif isinstance(raw_preds, list):
            predicates = [str(p) for p in raw_preds if str(p).strip()]
        else:
            predicates = []
        if not predicates:
            raise ValueError("Missing required argument: predicates")
        timeout_s = float(args.get("timeout_s", args.get("timeout", 15.0)))
        poll_ms = int(args.get("poll_interval_ms", args.get("poll_ms", 200)))
        return backend.wait_until(predicates, timeout_s=timeout_s, poll_interval_ms=poll_ms)

    if name == "osrs_project_tiles":
        raw_tiles = args.get("tiles")
        if raw_tiles is None:
            raise ValueError("Missing required argument: tiles")
        tiles = parse_tiles_list(raw_tiles)
        return backend.project_tiles(tiles)

    if name == "osrs_next_hop":
        raw_dest = args.get("dest", args.get("destination"))
        if raw_dest is None or (isinstance(raw_dest, str) and not raw_dest.strip()):
            raise ValueError("Missing required argument: dest")
        dest_nh: str | tuple[int, int, int]
        if isinstance(raw_dest, (list, tuple)) and len(raw_dest) >= 2:
            plane = int(raw_dest[2]) if len(raw_dest) >= 3 else 0
            dest_nh = (int(raw_dest[0]), int(raw_dest[1]), plane)
        else:
            dest_nh = str(raw_dest)
        lead_tiles = int(args.get("lead_tiles", args.get("lead", 5)))
        hop_tiles = int(args.get("hop_tiles", args.get("hop", 12)))
        arrive_radius = int(args.get("arrive_radius", args.get("arrive", 2)))
        return backend.next_hop(dest_nh, lead_tiles=lead_tiles, hop_tiles=hop_tiles, arrive_radius=arrive_radius)

    if name == "osrs_player":
        return backend.player_state()

    if name == "osrs_dialogue":
        return backend.dialogue_state()

    if name == "osrs_dialogue_next":
        raw_choices = args.get("choices")
        choices: list[str] | None = None
        if isinstance(raw_choices, str):
            choices = [raw_choices] if raw_choices.strip() else None
        elif isinstance(raw_choices, list):
            choices = [str(c) for c in raw_choices if str(c).strip()] or None
        raw_preset = args.get("preset")
        preset = str(raw_preset) if (raw_preset is not None and str(raw_preset).strip() != "") else None
        raw_cache = args.get("cache_path")
        cache_path = str(raw_cache) if (raw_cache is not None and str(raw_cache).strip() != "") else None
        return backend.dialogue_next(choices=choices, preset=preset, cache_path=cache_path)

    if name == "osrs_menu":
        return backend.menu_state()

    if name == "osrs_inventory":
        return backend.inventory_state()

    if name == "osrs_inv_next":
        op = str(args.get("op", "")).strip()
        if not op:
            raise ValueError("Missing required argument: op")
        raw_item = args.get("item")
        item = str(raw_item) if (raw_item is not None and str(raw_item).strip() != "") else None
        raw_target = args.get("target_item", args.get("target"))
        target_item = str(raw_target) if (raw_target is not None and str(raw_target).strip() != "") else None
        raw_keep = args.get("keep")
        keep: list[str] | None = None
        if isinstance(raw_keep, str):
            keep = [raw_keep] if raw_keep.strip() else None
        elif isinstance(raw_keep, list):
            keep = [str(k) for k in raw_keep if str(k).strip()] or None
        return backend.inv_next(op=op, item=item, target_item=target_item, keep=keep)

    if name == "osrs_object_next":
        obj_name = str(args.get("name", "")).strip()
        if not obj_name:
            raise ValueError("Missing required argument: name")
        raw_action = args.get("action")
        action = str(raw_action) if (raw_action is not None and str(raw_action).strip() != "") else None
        stop_when_full = bool(args.get("stop_when_full", True))
        max_distance = int(args.get("max_distance", args.get("max_dist", 16)))
        return backend.object_next(
            name=obj_name,
            action=action,
            stop_when_full=stop_when_full,
            max_distance=max_distance,
        )

    if name == "osrs_varbits":
        raw_ids = args.get("ids")
        if isinstance(raw_ids, int):
            ids = [raw_ids]
        elif isinstance(raw_ids, list):
            ids = [int(x) for x in raw_ids]
        else:
            ids = []
        if not ids:
            raise ValueError("Missing required argument: ids")
        return backend.varbits(ids)

    if name == "osrs_varbit_diffs":
        since_tick = int(args.get("since_tick", 0))
        limit = int(args.get("limit", 50))
        return backend.varbit_diffs(since_tick=since_tick, limit=limit)

    if name == "osrs_record_transcript":
        duration_s = float(args.get("duration_s", args.get("duration", 30.0)))
        poll_ms = int(args.get("poll_interval_ms", args.get("poll_ms", 600)))
        out_log = args.get("out_log", args.get("out"))
        out_jsonl = args.get("out_jsonl", args.get("jsonl"))
        return invoke_record_transcript(
            backend,
            duration_s=duration_s,
            poll_interval_ms=poll_ms,
            out_log=str(out_log) if out_log is not None else None,
            out_jsonl=str(out_jsonl) if out_jsonl is not None else None,
        )

    if name == "osrs_scorecard":
        duration_s = float(args.get("duration_s", args.get("duration", 10.0)))
        poll_ms = int(args.get("poll_interval_ms", args.get("poll_ms", 500)))
        out_jsonl = args.get("out_jsonl", args.get("out"))
        replay_dir = args.get("replay_dir")
        target_npc = args.get("target_npc")
        return invoke_scorecard(
            backend,
            duration_s=duration_s,
            poll_interval_ms=poll_ms,
            out_jsonl=str(out_jsonl) if out_jsonl is not None else None,
            replay_dir=str(replay_dir) if replay_dir is not None else None,
            target_npc=str(target_npc) if (target_npc is not None and str(target_npc).strip() != "") else None,
        )

    if name == "osrs_replay_npc":
        trace_path = str(args.get("trace_path", "")).strip()
        if not trace_path:
            raise ValueError("Missing required argument: trace_path")
        target = str(args.get("target", args.get("target_name", ""))).strip()
        if not target:
            raise ValueError("Missing required argument: target")
        radius = int(args.get("radius", 12))
        max_lines = int(args.get("max_lines", 200000))
        return invoke_npc_replay(trace_path, target, radius=radius, max_lines=max_lines, backend=backend)

    if name == "osrs_nearest_poi":
        query = str(args.get("query", "")).strip()
        if not query:
            raise ValueError("Missing required argument: query")
        limit = int(args.get("limit", 5))
        return backend.nearest_poi(query, limit=limit)

    if name == "osrs_search_atlas":
        query = str(args.get("query", "")).strip()
        if not query:
            raise ValueError("Missing required argument: query")
        kind = args.get("kind")
        limit = int(args.get("limit", 10))
        return backend.search_atlas(query, kind=str(kind) if kind is not None else None, limit=limit)

    if name == "osrs_inspect_tile":
        if "x" in args and "y" in args and args["x"] is not None and args["y"] is not None:
            x = int(args["x"])
            y = int(args["y"])
            plane = int(args["plane"]) if args.get("plane") is not None else None
        else:
            snap = snapshot_to_dict(backend.snapshot())
            x, y, plane = _extract_xy_plane(snap.get("player") or {})
        return backend.inspect_tile(x, y, plane=plane)

    if name == "osrs_plan_route":
        raw_dest = args.get("dest", args.get("destination"))
        if raw_dest is None or (isinstance(raw_dest, str) and not raw_dest.strip()):
            raise ValueError("Missing required argument: dest")
        dest: str | tuple[int, int, int]
        if isinstance(raw_dest, (list, tuple)) and len(raw_dest) >= 2:
            plane = int(raw_dest[2]) if len(raw_dest) >= 3 else 0
            dest = (int(raw_dest[0]), int(raw_dest[1]), plane)
        else:
            dest = str(raw_dest)
        return backend.plan_route(dest)

    if name == "osrs_ge_price":
        item = str(args.get("item", args.get("item_query", ""))).strip()
        if not item:
            raise ValueError("Missing required argument: item")
        offline = bool(args.get("offline", False))
        return backend.ge_price(item, offline=offline)

    if name == "osrs_alpha_scan":
        category = str(args.get("category", "all"))
        budget_gp = int(args.get("budget_gp", args.get("budget", 15_000_000)))
        limit = int(args.get("limit", 10))
        offline = bool(args.get("offline", False))
        return invoke_alpha_scan(
            budget_gp=budget_gp,
            category=category,
            offline=offline,
            limit=limit,
            backend=backend,
        )

    if name == "osrs_ge":
        return backend.ge_state()

    if name == "osrs_ge_next":
        action = str(args.get("action", "")).strip()
        if not action:
            raise ValueError("Missing required argument: action")
        raw_item = args.get("item")
        item = str(raw_item) if (raw_item is not None and str(raw_item).strip() != "") else None
        qty = int(args.get("qty", 1))
        price = int(args["price"]) if args.get("price") is not None else None
        slot = int(args["slot"]) if args.get("slot") is not None else None
        bump_pct = int(args.get("bump_pct", args.get("bump", 5)))
        to_bank = bool(args.get("to_bank", not bool(args.get("to_inv", False))))
        return backend.ge_next(action=action, item=item, qty=qty, price=price, slot=slot, bump_pct=bump_pct, to_bank=to_bank)

    if name == "osrs_ge_batch":
        raw_items = args.get("items")
        if raw_items is None:
            raise ValueError("Missing required argument: items")
        items = normalize_ge_batch_items(raw_items)
        to_bank = bool(args.get("to_bank", not bool(args.get("to_inv", False))))
        default_bump_pct = int(args.get("default_bump_pct", args.get("bump_pct", args.get("bump", 10))))
        return backend.ge_batch(items, to_bank=to_bank, default_bump_pct=default_bump_pct)

    if name == "osrs_bank":
        raw_name = args.get("name")
        bname = str(raw_name) if (raw_name is not None and str(raw_name).strip() != "") else None
        return backend.bank_state(name=bname)

    if name == "osrs_bank_next":
        action = str(args.get("action", "")).strip()
        if not action:
            raise ValueError("Missing required argument: action")
        raw_item = args.get("item")
        item = str(raw_item) if (raw_item is not None and str(raw_item).strip() != "") else None
        qty = str(args.get("qty", "all"))
        noted = bool(args.get("noted", False))
        return backend.bank_next(action=action, item=item, qty=qty, noted=noted)

    if name == "osrs_makex":
        return backend.makex_state()

    if name == "osrs_makex_next":
        raw_item = args.get("item")
        item = str(raw_item) if (raw_item is not None and str(raw_item).strip() != "") else None
        return backend.makex_next(item=item)

    if name == "osrs_spells":
        return backend.spells_state()

    if name == "osrs_spell_next":
        spell = str(args.get("spell", "")).strip()
        if not spell:
            raise ValueError("Missing required argument: spell")
        raw_item = args.get("target_item", args.get("item"))
        target_item = str(raw_item) if (raw_item is not None and str(raw_item).strip() != "") else None
        alch_slot = int(args.get("alch_slot", 11))
        return backend.spell_next(spell=spell, target_item=target_item, alch_slot=alch_slot)

    if name == "osrs_prayer":
        return backend.prayer_state()

    if name == "osrs_prayer_next":
        raw_pray = args.get("pray", args.get("prayer"))
        pray = str(raw_pray) if (raw_pray is not None and str(raw_pray).strip() != "") else None
        quick = bool(args.get("quick", False))
        enable = bool(args.get("enable", True))
        return backend.prayer_next(pray=pray, quick=quick, enable=enable)

    if name == "osrs_loot_next":
        min_value_gp = int(args.get("min_value_gp", args.get("min_gp", 500)))
        raw_always = args.get("always_loot", args.get("always"))
        always_loot: list[str] | None = None
        if isinstance(raw_always, str):
            always_loot = [raw_always] if raw_always.strip() else None
        elif isinstance(raw_always, list):
            always_loot = [str(a) for a in raw_always if str(a).strip()] or None
        max_distance = int(args.get("max_distance", args.get("max_dist", 12)))
        live_prices = bool(args.get("live_prices", False))
        return backend.loot_next(
            min_value_gp=min_value_gp,
            always_loot=always_loot,
            max_distance=max_distance,
            live_prices=live_prices,
        )

    if name == "osrs_combat_next":
        raw_target = args.get("target")
        target = str(raw_target) if (raw_target is not None and str(raw_target).strip() != "") else None
        eat_hp = int(args["eat_hp"]) if args.get("eat_hp") is not None else None
        eat_pct = float(args.get("eat_pct", 0.55))
        pray_below = int(args.get("pray_below", 15))
        raw_protect = args.get("protect")
        protect = str(raw_protect) if (raw_protect is not None and str(raw_protect).strip() != "") else None
        spec_at = int(args["spec_at"]) if args.get("spec_at") is not None else None
        max_distance = int(args.get("max_distance", args.get("max_dist", 12)))
        return backend.combat_next(
            target=target,
            eat_hp=eat_hp,
            eat_pct=eat_pct,
            pray_below=pray_below,
            protect=protect,
            spec_at=spec_at,
            max_distance=max_distance,
        )

    if name == "osrs_equipment":
        return backend.equipment_state()

    if name == "osrs_teleport_next":
        raw_dest = args.get("dest", args.get("destination"))
        if raw_dest is None or (isinstance(raw_dest, str) and not raw_dest.strip()):
            raise ValueError("Missing required argument: dest")
        dest_tp: str | tuple[int, int, int]
        if isinstance(raw_dest, (list, tuple)) and len(raw_dest) >= 2:
            plane = int(raw_dest[2]) if len(raw_dest) >= 3 else 0
            dest_tp = (int(raw_dest[0]), int(raw_dest[1]), plane)
        else:
            dest_tp = str(raw_dest)
        raw_unlocks = args.get("unlocked_networks", args.get("unlock"))
        unlocks: list[str] | None = None
        if isinstance(raw_unlocks, str):
            unlocks = [u.strip() for u in raw_unlocks.split(",") if u.strip()] or None
        elif isinstance(raw_unlocks, list):
            parsed_u: list[str] = []
            for entry in raw_unlocks:
                parsed_u.extend(u.strip() for u in str(entry).split(",") if u.strip())
            unlocks = parsed_u or None
        allow_home = bool(args.get("allow_home_tele", not bool(args.get("no_home_tele", False))))
        return backend.teleport_next(dest_tp, unlocked_networks=unlocks, allow_home_tele=allow_home)

    if name == "osrs_ge_reprice":
        offline = bool(args.get("offline", False))
        bump_pct = int(args.get("bump_pct", args.get("bump", 5)))
        return backend.ge_reprice(offline=offline, bump_pct=bump_pct)

    if name == "osrs_poh":
        return backend.poh_state()

    if name == "osrs_poh_next":
        raw_target = args.get("target")
        target = str(raw_target) if (raw_target is not None and str(raw_target).strip() != "") else None
        prefer_visit_last = bool(args.get("prefer_visit_last", not bool(args.get("no_visit_last", False))))
        require_altar = bool(args.get("require_altar", args.get("altar", False)))
        return backend.poh_next(target=target, prefer_visit_last=prefer_visit_last, require_altar=require_altar)

    if name == "osrs_bank_batch":
        raw_items = args.get("items")
        if raw_items is None:
            raise ValueError("Missing required argument: items")
        items = normalize_bank_batch_items(raw_items)
        deposit_first = bool(args.get("deposit_first", not bool(args.get("no_deposit", False))))
        return backend.bank_batch(items, deposit_first=deposit_first)

    if name == "osrs_modals":
        world = int(args["world"]) if args.get("world") is not None else None
        return backend.ui_modals_state(world=world)

    if name == "osrs_modal_next":
        raw_w = args.get("target_world", args.get("world"))
        target_world = int(raw_w) if raw_w is not None else None
        return backend.ui_modal_next(target_world=target_world)

    if name == "osrs_travel_ui":
        return invoke_travel_ui(backend)

    if name == "osrs_travel_ui_next":
        target = str(args.get("target", args.get("dest", args.get("destination", "")))).strip()
        if not target:
            raise ValueError("Missing required argument: target")
        return invoke_travel_ui_next(backend, target)

    if name == "osrs_farming":
        return invoke_farming_state(backend)

    if name == "osrs_farm_next":
        birdhouses = bool(args.get("birdhouses", False))
        raw_seed = args.get("seed")
        seed = str(raw_seed) if (raw_seed is not None and str(raw_seed).strip() != "") else None
        return invoke_farm_next(backend, birdhouses=birdhouses, seed=seed)

    if name == "osrs_shop":
        return invoke_shop_state(backend)

    if name == "osrs_shop_next":
        action = str(args.get("action", "buy"))
        raw_item = args.get("item")
        item = str(raw_item) if (raw_item is not None and str(raw_item).strip() != "") else None
        qty = int(args.get("qty", 1))
        return invoke_shop_next(backend, action=action, item=item, qty=qty)

    if name == "osrs_clue":
        return invoke_clue_state(backend)

    if name == "osrs_clue_next":
        return invoke_clue_next(backend)

    raise ValueError(f"Unknown MCP tool: {name}")


def handle_mcp_request(backend: Any, req: dict[str, Any]) -> dict[str, Any] | None:
    """Process one parsed JSON-RPC 2.0 MCP message. Returns None for notifications."""
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "serverInfo": {"name": MCP_SERVER_NAME, "version": MCP_SERVER_VERSION},
                "capabilities": {"tools": {}},
            },
        }

    if method in ("notifications/initialized", "notifications/cancelled"):
        return None

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}

    if method == "tools/call":
        tname = str(params.get("name", ""))
        targs = params.get("arguments") or {}
        if not isinstance(targs, dict):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"isError": True, "content": [{"type": "text", "text": "arguments must be an object"}]},
            }
        try:
            out = dispatch_mcp_tool(backend, tname, targs)
            text = out if isinstance(out, str) else json.dumps(out, separators=(",", ":"))
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": text}]},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"isError": True, "content": [{"type": "text", "text": str(exc)}]},
            }

    if req_id is None:
        return None

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def run_mcp_stdio(
    backend: Any,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> int:
    """Serve JSON-RPC 2.0 MCP stdio loop."""
    inp = stdin if stdin is not None else sys.stdin
    out = stdout if stdout is not None else sys.stdout

    for raw in inp:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            out.write(json.dumps(err, separators=(",", ":")) + "\n")
            out.flush()
            continue

        if not isinstance(req, dict):
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request"},
            }
            out.write(json.dumps(err, separators=(",", ":")) + "\n")
            out.flush()
            continue

        resp = handle_mcp_request(backend, req)
        if resp is not None:
            out.write(json.dumps(resp, separators=(",", ":")) + "\n")
            out.flush()
    return 0
