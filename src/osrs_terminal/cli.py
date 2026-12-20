"""CLI entry point for `osrs-terminal` (`osrs_terminal.cli`).

Python 3.12 stdlib only. Strictly read-only against live OSRS/RuneLite.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Callable, Sequence

from .diaries import format_diaries
from .mcp_server import run_mcp_stdio
from .rpc_server import serve_rpc
from .shortcuts import format_shortcuts
from .tui import (
    ALPHA_CATEGORIES,
    _extract_xy_plane,
    _parse_dest,
    format_alpha_scan,
    format_bank_batch,
    format_bank_next,
    format_bank_state,
    format_clue_next,
    format_clue_state,
    format_combat,
    format_combat_next,
    format_dialogue_next,
    format_dialogue_state,
    format_entities,
    format_equipment_state,
    format_farm_next,
    format_farming_state,
    format_ge_batch,
    format_ge_next,
    format_ge_price,
    format_ge_reprice,
    format_ge_state,
    format_health,
    format_inv_next,
    format_inventory_state,
    format_loot_next,
    format_makex_next,
    format_makex_state,
    format_menu_state,
    format_next_hop,
    format_npc_replay,
    format_object_next,
    format_player_state,
    format_poh_next,
    format_poh_state,
    format_pois,
    format_quests,
    format_prayer_next,
    format_prayer_state,
    format_projections,
    format_route,
    format_scorecard,
    format_search_results,
    format_shop_next,
    format_shop_state,
    format_spell_next,
    format_spells_state,
    format_teleport_next,
    format_tile,
    format_transcript_summary,
    format_travel_ui,
    format_travel_ui_next,
    format_ui_modal_next,
    format_ui_modals,
    format_varbit_diffs,
    format_varbits,
    format_vars_state,
    format_wait_result,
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
    parse_bank_batch_item,
    parse_ge_batch_item,
    parse_tile_arg,
    parse_tiles_list,
    render_frame,
    run_repl,
    run_watch,
    snapshot_to_dict,
)


def _add_global_flags(parser: argparse.ArgumentParser, *, suppress_defaults: bool = False) -> None:
    d_mode: Any = argparse.SUPPRESS if suppress_defaults else "auto"
    d_none: Any = argparse.SUPPRESS if suppress_defaults else None
    d_false: Any = argparse.SUPPRESS if suppress_defaults else False
    parser.add_argument(
        "--mode",
        choices=["auto", "rpc", "live-trace", "mock"],
        default=d_mode,
        help="Backend data source mode (default: auto).",
    )
    parser.add_argument("--rpc-url", default=d_none, help="Explicit RuneLiteRpcPlugin URL (e.g. http://127.0.0.1:37800).")
    parser.add_argument("--trace-dir", default=d_none, help="Explicit directory containing npc-target-*.jsonl traces.")
    parser.add_argument("--atlas-db", default=d_none, help="Explicit path to OSRS Atlas SQLite database.")
    parser.add_argument("--no-wikisync", action="store_true", default=d_false, help="Disable local WikiSync WebSocket tap.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="osrs-term",
        description="Fast terminal TUI, CLI, loopback JSON-RPC, and MCP client for live RuneLite / OSRS.",
    )
    _add_global_flags(parser, suppress_defaults=False)

    sub_common = argparse.ArgumentParser(add_help=False)
    _add_global_flags(sub_common, suppress_defaults=True)

    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", parents=[sub_common], help="Show backend health and compact player/world summary.")
    p_status.add_argument("--full", action="store_true", help="Include full non-compact snapshot (up to 128 entities).")
    p_status.add_argument("--fields", default=None, help="Comma-separated snapshot fields to include (e.g. player,dialogue,recent_chat).")
    p_status.add_argument("--json", action="store_true", help="Output JSON.")

    p_look = sub.add_parser("look", parents=[sub_common], help="Render one minimap + HUD frame.")
    p_look.add_argument("--no-color", action="store_true", help="Disable ANSI colors.")
    p_look.add_argument("--radius-x", type=int, default=14, help="Horizontal minimap radius (default: 14).")
    p_look.add_argument("--radius-y", type=int, default=7, help="Vertical minimap radius (default: 7).")

    p_watch = sub.add_parser("watch", parents=[sub_common], help="Live-refreshing terminal HUD (Ctrl-C to exit).")
    p_watch.add_argument("--interval-ms", type=int, default=600, help="Refresh interval in ms (default: 600).")
    p_watch.add_argument("--no-color", action="store_true", help="Disable ANSI colors.")
    p_watch.add_argument("--radius-x", type=int, default=14, help="Horizontal minimap radius (default: 14).")
    p_watch.add_argument("--radius-y", type=int, default=7, help="Vertical minimap radius (default: 7).")

    p_tui = sub.add_parser("tui", parents=[sub_common], help="Launch interactive `osrs>` terminal REPL.")
    p_tui.add_argument("--no-color", action="store_true", help="Disable ANSI colors.")

    p_ent = sub.add_parser("entities", parents=[sub_common], help="List nearby NPCs, objects, and ground items.")
    p_ent.add_argument("--radius", type=int, default=20, help="Tile radius (default: 20).")
    p_ent.add_argument("--name", default=None, help="Case-insensitive substring filter on entity name.")
    p_ent.add_argument("--all", action="store_true", dest="include_all", help="Include non-actionable static scenery objects.")
    p_ent.add_argument("--tile", default=None, help="Filter near/at world tile 'X,Y,P' or 'X,Y'.")
    p_ent.add_argument("--limit", type=int, default=64, help="Max entities per category (default: 64).")
    p_ent.add_argument("--json", action="store_true", help="Output JSON.")

    p_wait = sub.add_parser("wait", parents=[sub_common], help="Wait for one or more SSE/live state predicates.")
    p_wait.add_argument(
        "--until",
        action="append",
        required=True,
        help="Stop predicate (repeatable): tile_within=X,Y,P,R | dest_remaining<=K | plane_changed | plane=N | dialogue | dialogue_advance | menu | chat=<substr> | inv_delta | inv_full | inv_empty | idle_ticks=N | xp_drop[=<skill>] | varbit_change[=<id>] | bank_open | bank_closed | ge_open | ge_filled | makex_open | makex_closed | cutscene_end | poh_open | quest_scroll_open | selection | combat | dismissible | obstacle | stationary_ticks=N | tick=+N",
    )
    p_wait.add_argument("--timeout", type=float, default=15.0, help="Timeout in seconds (default: 15).")
    p_wait.add_argument("--poll-ms", type=int, default=200, help="Fallback poll interval in ms (default: 200).")
    p_wait.add_argument("--json", action="store_true", help="Output JSON.")

    p_proj = sub.add_parser("project", parents=[sub_common], help="Project 1..32 world tiles into live minimap/canvas coordinates.")
    p_proj.add_argument("tiles", nargs="+", help="One or more tiles formatted as 'x,y' or 'x,y,p' (max 32).")
    p_proj.add_argument("--json", action="store_true", help="Output JSON.")

    p_nh = sub.add_parser("next-hop", parents=[sub_common], help="Plan next continuous-movement hop with live projection and interrupt/obstacle checks.")
    p_nh.add_argument("dest", nargs="+", help="Destination landmark name or 'x,y[,p]' / 'x y [p]'.")
    p_nh.add_argument("--lead", type=int, default=5, help="Pre-arrival lead threshold in tiles (default: 5).")
    p_nh.add_argument("--hop", type=int, default=12, help="Target hop distance in tiles (default: 12).")
    p_nh.add_argument("--arrive", type=int, default=2, help="Arrival Chebyshev radius in tiles (default: 2).")
    p_nh.add_argument("--json", action="store_true", help="Output JSON.")

    p_shortcuts = sub.add_parser("shortcuts", help="List Agility shortcuts unlocked at a level.")
    p_shortcuts.add_argument("--agility", type=int, default=1, help="Agility level to evaluate (default: 1).")
    p_shortcuts.add_argument("--json", action="store_true", help="Output JSON.")

    p_player = sub.add_parser("player", parents=[sub_common], help="Fast micro-read of current player state.")
    p_player.add_argument("--json", action="store_true", help="Output JSON.")

    p_dlg = sub.add_parser("dialogue", parents=[sub_common], help="Fast micro-read of active dialogue and input prompt.")
    p_dlg.add_argument("--json", action="store_true", help="Output JSON.")

    p_dnext = sub.add_parser("dialogue-next", parents=[sub_common], help="Plan next fast-skip dialogue step (continue, preset/choice match, wait, or done).")
    p_dnext.add_argument("--choose", action="append", default=None, help="Preferred option substring to match (repeatable).")
    p_dnext.add_argument("--preset", default=None, help="Optional built-in quest dialogue preset (e.g. rune_mysteries, restless_ghost).")
    p_dnext.add_argument("--cache-path", default=None, help="Optional DialogueCache JSON path for panel predictions.")
    p_dnext.add_argument("--json", action="store_true", help="Output JSON.")

    p_menu = sub.add_parser("menu", parents=[sub_common], help="Fast micro-read of current right-click menu state.")
    p_menu.add_argument("--json", action="store_true", help="Output JSON.")

    p_vb = sub.add_parser("varbits", parents=[sub_common], help="Read live varbit values by ID.")
    p_vb.add_argument("ids", nargs="+", type=int, help="One or more integer varbit IDs.")
    p_vb.add_argument("--json", action="store_true", help="Output JSON.")

    p_vars = sub.add_parser("vars", parents=[sub_common], help="Batch-read live varbits and varps (up to 256 combined IDs).")
    p_vars.add_argument(
        "--varbits",
        nargs="+",
        action="extend",
        default=[],
        help="Varbit ID(s), comma- or space-separated (e.g. 276,4102).",
    )
    p_vars.add_argument(
        "--varps",
        nargs="+",
        action="extend",
        default=[],
        help="Varp ID(s), comma- or space-separated (e.g. 172,365).",
    )
    p_vars.add_argument("--json", action="store_true", help="Output JSON.")

    p_vbd = sub.add_parser("varbit-diffs", parents=[sub_common], help="List recent live varbit/varp changes since a game tick.")
    p_vbd.add_argument("--since-tick", type=int, default=0, help="Only include diffs after this game tick (default: 0).")
    p_vbd.add_argument("--limit", type=int, default=50, help="Max diffs to return (default: 50).")
    p_vbd.add_argument("--json", action="store_true", help="Output JSON.")

    p_rec = sub.add_parser("record", parents=[sub_common], help="Record an RSProx-style diff-only per-tick transcript (0 bytes on idle ticks).")
    p_rec.add_argument("--duration", type=float, default=30.0, help="Recording duration in seconds (default: 30).")
    p_rec.add_argument("--poll-ms", type=int, default=600, help="Polling interval in ms (default: 600).")
    p_rec.add_argument("--out", default=None, help="Optional human-readable diff .log output path.")
    p_rec.add_argument("--jsonl", default=None, help="Optional compact diff .jsonl output path.")
    p_rec.add_argument("--json", action="store_true", help="Output JSON.")

    p_inv = sub.add_parser("inventory", parents=[sub_common], help="Fast micro-read of inventory slots, hitboxes, actions, and active tab.")
    p_inv.add_argument("--json", action="store_true", help="Output JSON.")

    p_equip = sub.add_parser("equipment", parents=[sub_common], help="Fast micro-read of worn equipment slots, teleport actions, and hitboxes.")
    p_equip.add_argument("--json", action="store_true", help="Output JSON.")

    p_inv_next = sub.add_parser("inv-next", parents=[sub_common], help="Plan an inventory item operation (drop_all, eat, drink, equip, use_on, use_on_batch, etc.).")
    p_inv_next.add_argument(
        "op",
        choices=["drop", "drop_all", "eat", "drink", "equip", "use", "use_on", "use_on_batch", "open", "bury", "find"],
        help="Inventory operation to plan.",
    )
    p_inv_next.add_argument("--item", default=None, help="Case-insensitive item name substring.")
    p_inv_next.add_argument("--target", default=None, help="Target item substring for `use_on`.")
    p_inv_next.add_argument("--keep", action="append", default=None, help="Item substring to preserve during `drop_all` (repeatable).")
    p_inv_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_obj_next = sub.add_parser("object-next", parents=[sub_common], help="Plan next world-object skilling interaction (trees, rocks, obstacles, altars).")
    p_obj_next.add_argument("name", nargs="+", help="Object name substring.")
    p_obj_next.add_argument("--action", default=None, help="Optional action verb substring (e.g. Chop, Mine, Pray-at).")
    p_obj_next.add_argument("--max-dist", type=int, default=16, help="Max Chebyshev tile distance (default: 16).")
    p_obj_next.add_argument("--allow-full", action="store_true", help="Continue interacting even when inventory is full.")
    p_obj_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_ge = sub.add_parser("ge", parents=[sub_common], help="Fast micro-read of live Grand Exchange interface, slots, and controls.")
    p_ge.add_argument("--json", action="store_true", help="Output JSON.")

    p_ge_next = sub.add_parser("ge-next", parents=[sub_common], help="Plan next Grand Exchange step (buy, sell, collect, abort, status).")
    p_ge_next.add_argument("action", choices=["buy", "sell", "collect", "abort", "status"], help="GE action to plan.")
    p_ge_next.add_argument("--item", default=None, help="Item name substring.")
    p_ge_next.add_argument("--qty", type=int, default=1, help="Order quantity (default: 1).")
    p_ge_next.add_argument("--price", type=int, default=None, help="Explicit unit price in GP.")
    p_ge_next.add_argument("--slot", type=int, default=None, help="Explicit GE slot index (0..7).")
    p_ge_next.add_argument("--bump", type=int, default=5, help="Guide price bump percentage (default: 5).")
    p_ge_next.add_argument("--to-inv", action="store_true", help="Collect filled offers to inventory instead of bank (default: collect to bank).")
    p_ge_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_ge_batch = sub.add_parser("ge-batch", parents=[sub_common], help="Plan an 8-slot Grand Exchange shopping-list batch with automatic collect-to-bank.")
    p_ge_batch.add_argument("--item", action="append", default=None, help='Shopping list entry "Name:Qty[:Price]" or "buy|sell:Name:Qty[:Price]" (repeatable).')
    p_ge_batch.add_argument("--file", default=None, help="JSON file containing a list of {item, qty, price?, action?} entries.")
    p_ge_batch.add_argument("--bump", type=int, default=10, help="Default guide price bump percentage (default: 10).")
    p_ge_batch.add_argument("--to-inv", action="store_true", help="Collect filled offers to inventory instead of bank (default: collect to bank).")
    p_ge_batch.add_argument("--json", action="store_true", help="Output JSON.")

    p_ge_reprice = sub.add_parser("ge-reprice", parents=[sub_common], help="Inspect active GE offers vs Wiki prices and flag stale orders for repricing.")
    p_ge_reprice.add_argument("--offline", action="store_true", help="Use built-in offline market snapshot instead of live Wiki prices.")
    p_ge_reprice.add_argument("--bump", type=int, default=5, help="Suggested reprice bump percentage (default: 5).")
    p_ge_reprice.add_argument("--json", action="store_true", help="Output JSON.")

    p_bank = sub.add_parser("bank", parents=[sub_common], help="Fast micro-read of live Bank interface, visible items, and controls.")
    p_bank.add_argument("--name", default=None, help="Case-insensitive substring filter on visible bank items.")
    p_bank.add_argument("--json", action="store_true", help="Output JSON.")

    p_bank_next = sub.add_parser("bank-next", parents=[sub_common], help="Plan next Bank step (deposit_all, deposit_gear, withdraw, close).")
    p_bank_next.add_argument("action", choices=["deposit_all", "deposit_gear", "withdraw", "close"], help="Bank action to plan.")
    p_bank_next.add_argument("--item", default=None, help="Item name substring to withdraw.")
    p_bank_next.add_argument("--qty", default="all", help="Withdraw quantity mode: 1, 5, 10, x, all, or numeric (default: all).")
    p_bank_next.add_argument("--noted", action="store_true", help="Withdraw item as bank notes.")
    p_bank_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_bank_batch = sub.add_parser("bank-batch", parents=[sub_common], help="Plan multi-item Bank preset loadout (deposit_first + Withdraw-X reuse).")
    p_bank_batch.add_argument("--item", action="append", default=None, help='Preset item spec "Name:Qty[:noted]" or "Name:all[:noted]" (repeatable).')
    p_bank_batch.add_argument("--file", default=None, help="JSON file containing a list of {item, qty, noted?} entries.")
    p_bank_batch.add_argument("--no-deposit", action="store_true", help="Skip depositing unrelated inventory items before withdrawing.")
    p_bank_batch.add_argument("--json", action="store_true", help="Output JSON.")

    p_poh = sub.add_parser("poh", parents=[sub_common], help="Fast micro-read of W330 PoH House Board, Portal Nexus, and Ornate Jewellery Box.")
    p_poh.add_argument("--json", action="store_true", help="Output JSON.")

    p_poh_next = sub.add_parser("poh-next", parents=[sub_common], help="Plan next W330 PoH host entry, Portal Nexus, or Jewellery Box step.")
    p_poh_next.add_argument("--target", default=None, help="Destination substring for Portal Nexus or Jewellery Box.")
    p_poh_next.add_argument("--altar", action="store_true", help="Require a host with a Gilded Altar on the House Advertisement Board.")
    p_poh_next.add_argument("--no-visit-last", action="store_true", help="Pick best host from list instead of clicking Visit-Last.")
    p_poh_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_tui_state = sub.add_parser("travel-ui", parents=[sub_common], help="Fast micro-read of Quest Travel UIs (Fairy Ring 398/381, Spirit Tree 187, Glider 138, Charter 72).")
    p_tui_state.add_argument("--json", action="store_true", help="Output JSON.")

    p_tui_next = sub.add_parser("travel-ui-next", parents=[sub_common], help="Plan next Quest Travel UI click/hotkey step (Fairy Ring dial/log, Spirit Tree, Glider, Charter, Minigame tab).")
    p_tui_next.add_argument("dest", nargs="*", help="Optional positional destination code or name (e.g. DKR, Edgeville, Grand Tree).")
    p_tui_next.add_argument("--target", default=None, help="Destination code, hotkey, or name (e.g. --target DKR).")
    p_tui_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_farm = sub.add_parser("farming", parents=[sub_common], help="Read live Farming patch varbits (4771..4775) and Fossil Island birdhouse varps (1626..1629).")
    p_farm.add_argument("--json", action="store_true", help="Output JSON.")

    p_farm_next = sub.add_parser("farm-next", parents=[sub_common], help="Plan next Farming patch or Birdhouse step.")
    p_farm_next.add_argument("--birdhouses", action="store_true", help="Plan Fossil Island birdhouse run instead of farming patches.")
    p_farm_next.add_argument("--seed", default=None, help="Optional seed/log name hint (e.g. Ranarr seed, Redwood logs).")
    p_farm_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_shop = sub.add_parser("shop", parents=[sub_common], help="Read live NPC Shop interface (group 300: stock, slot boxes, buy mode).")
    p_shop.add_argument("--json", action="store_true", help="Output JSON.")

    p_shop_next = sub.add_parser("shop-next", parents=[sub_common], help="Plan next NPC Shop buy/sell step (Buy-1/5/10/50).")
    p_shop_next.add_argument("--action", choices=["buy", "sell"], default="buy", help="Shop action (default: buy).")
    p_shop_next.add_argument("--item", default=None, help="Item name substring.")
    p_shop_next.add_argument("--qty", type=int, default=1, help="Desired quantity (default: 1).")
    p_shop_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_clue = sub.add_parser("clue", parents=[sub_common], help="Read live Clue Scroll text (203), 5x5 Sliding Puzzle (306), or Map (205).")
    p_clue.add_argument("--json", action="store_true", help="Output JSON.")

    p_clue_next = sub.add_parser("clue-next", parents=[sub_common], help="Plan next Clue Scroll step or deterministic 5x5 sliding puzzle click.")
    p_clue_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_modals = sub.add_parser("modals", parents=[sub_common], help="Fast micro-read of Cutscene, Quest Scroll, Welcome Screen, and World Switcher modals.")
    p_modals.add_argument("--world", type=int, default=None, help="Optional world number filter for World Switcher.")
    p_modals.add_argument("--json", action="store_true", help="Output JSON.")

    p_quests = sub.add_parser("quests", parents=[sub_common], help="Read quest progress (id/name/state) and quest-journal lines.")
    p_quests.add_argument("--name", default=None, help="Case-insensitive substring filter on quest name.")
    p_quests.add_argument("--state", choices=["NOT_STARTED", "IN_PROGRESS", "FINISHED"], default=None, help="Quest state filter.")
    p_quests.add_argument("--json", action="store_true", help="Output JSON.")

    p_diaries = sub.add_parser(
        "diaries",
        parents=[sub_common],
        help="Read Achievement Diary tier/task completion (all 12 regions x 4 tiers) + open scroll text in 1 RPC.",
    )
    p_diaries.add_argument("region_pos", nargs="?", default=None, help="Optional region name or alias (e.g. lumbridge, varrock, ardougne).")
    p_diaries.add_argument("--region", default=None, help="Region name or alias filter (e.g. lumbridge, varrock, ardougne, karamja).")
    p_diaries.add_argument("--tier", default=None, help="Tier filter: easy, medium, hard, or elite.")
    p_diaries.add_argument("--all-tasks", action="store_true", help="Include completed task labels in addition to remaining tasks.")
    p_diaries.add_argument("--no-scroll", action="store_true", help="Skip reading open Quest/Diary scroll lines.")
    p_diaries.add_argument("--json", action="store_true", help="Output JSON.")

    p_guide = sub.add_parser("quest-guide", parents=[sub_common], help="Read-only varp/varbit-indexed quest step pointer.")
    p_guide.add_argument("--name", required=True, help="Quest name or alias.")
    p_guide.add_argument("--all-steps", action="store_true", help="Include the complete registered stage table.")
    p_guide.add_argument("--json", action="store_true", help="Output JSON.")

    p_combat = sub.add_parser("combat", parents=[sub_common], help="Fast micro-read of combat and spellbook autocast telemetry.")
    p_combat.add_argument("--json", action="store_true", help="Output JSON.")

    p_modal_next = sub.add_parser("modal-next", parents=[sub_common], help="Plan next modal wait/dismissal or world-switch step.")
    p_modal_next.add_argument("--world", type=int, default=None, help="Optional target world number to select when World Switcher is open.")
    p_modal_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_makex = sub.add_parser("makex", parents=[sub_common], help="Fast micro-read of Make-X / production interface (widget 270).")
    p_makex.add_argument("--json", action="store_true", help="Output JSON.")

    p_makex_next = sub.add_parser("makex-next", parents=[sub_common], help="Plan Make-X item selection / Spacebar start step.")
    p_makex_next.add_argument("--item", default=None, help="Optional output item name substring.")
    p_makex_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_spells = sub.add_parser("spells", parents=[sub_common], help="Fast micro-read of live spellbook, magic level, and alch cooldown.")
    p_spells.add_argument("--json", action="store_true", help="Output JSON.")

    p_spell_next = sub.add_parser("spell-next", parents=[sub_common], help="Plan next spell cast (High/Low Alch with slot-11 alignment, teleports, etc.).")
    p_spell_next.add_argument("spell", nargs="+", help="Spell name or shorthand (e.g. high_alch, varrock, house).")
    p_spell_next.add_argument("--item", default=None, help="Optional target item substring for alchemy spells.")
    p_spell_next.add_argument("--alch-slot", type=int, default=11, help="Preferred inventory slot for zero-mouse-travel alching (default: 11).")
    p_spell_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_prayer = sub.add_parser("prayer", parents=[sub_common], help="Fast micro-read of live prayer points, quick-prayer orb, and active prayers.")
    p_prayer.add_argument("--json", action="store_true", help="Output JSON.")

    p_prayer_next = sub.add_parser("prayer-next", parents=[sub_common], help="Plan quick-prayer or named overhead/boost prayer toggle.")
    p_prayer_next.add_argument("--pray", default=None, help="Prayer name or shorthand (melee, missiles, magic, piety, rigour, ...).")
    p_prayer_next.add_argument("--quick", action="store_true", help="Toggle the Quick-prayer orb instead of a named prayer.")
    p_prayer_next.add_argument("--off", action="store_true", help="Disable rather than enable the prayer.")
    p_prayer_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_loot_next = sub.add_parser("loot-next", parents=[sub_common], help="Plan GE-value-ranked ground item loot pickup (Mark of grace / clues prioritized).")
    p_loot_next.add_argument("--min-gp", type=int, default=500, help="Minimum estimated stack value in GP (default: 500).")
    p_loot_next.add_argument("--always", action="append", default=None, help="Item substring to always prioritize (repeatable).")
    p_loot_next.add_argument("--max-dist", type=int, default=12, help="Max Chebyshev tile distance (default: 12).")
    p_loot_next.add_argument("--live-prices", action="store_true", help="Hydrate live Wiki GE prices instead of offline/HA values.")
    p_loot_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_combat_next = sub.add_parser("combat-next", parents=[sub_common], help="Plan survival-first combat step (eat -> prayer -> overhead -> spec -> attack).")
    p_combat_next.add_argument("--target", default=None, help="Target NPC name substring.")
    p_combat_next.add_argument("--eat-hp", type=int, default=None, help="Absolute HP threshold to eat below.")
    p_combat_next.add_argument("--eat-pct", type=float, default=0.55, help="HP fraction threshold to eat below when --eat-hp is unset (default: 0.55).")
    p_combat_next.add_argument("--pray-below", type=int, default=15, help="Drink prayer potion when prayer points <= N (default: 15).")
    p_combat_next.add_argument("--protect", choices=["melee", "missiles", "magic"], default=None, help="Overhead protection prayer to maintain.")
    p_combat_next.add_argument("--spec-at", type=int, default=None, help="Enable special attack when spec >= N%%.")
    p_combat_next.add_argument("--max-dist", type=int, default=12, help="Max Chebyshev target distance (default: 12).")
    p_combat_next.add_argument("--json", action="store_true", help="Output JSON.")

    p_sc = sub.add_parser("scorecard", parents=[sub_common], help="Run rolling Watcher anomaly scorecard.")
    p_sc.add_argument("--duration", type=float, default=10.0, help="Observation duration in seconds (default: 10).")
    p_sc.add_argument("--poll-ms", type=int, default=500, help="Polling interval in ms (default: 500).")
    p_sc.add_argument("--target-npc", default=None, help="Optional target NPC name to benchmark room-to-dialogue timing.")
    p_sc.add_argument("--out", default=None, help="Optional JSONL telemetry output path.")
    p_sc.add_argument("--replay-dir", default=None, help="Optional directory to save anomaly replay windows.")
    p_sc.add_argument("--json", action="store_true", help="Output JSON.")

    p_rnpc = sub.add_parser("replay-npc", parents=[sub_common], help="Replay a JSONL trace to benchmark NPC targeting and ground-menu misses.")
    p_rnpc.add_argument("trace_path", help="Path to an osrs-terminal or npc-target JSONL trace file.")
    p_rnpc.add_argument("--target", required=True, help="Target NPC name substring to evaluate.")
    p_rnpc.add_argument("--radius", type=int, default=12, help="Room-entry Chebyshev tile radius (default: 12).")
    p_rnpc.add_argument("--max-lines", type=int, default=200000, help="Max trace lines to stream (default: 200000).")
    p_rnpc.add_argument("--json", action="store_true", help="Output JSON.")

    p_poi = sub.add_parser("poi", parents=[sub_common], help="Find nearest Atlas POIs matching query.")
    p_poi.add_argument("query", nargs="+", help="POI query (e.g. bank, altar, furnace).")
    p_poi.add_argument("--limit", type=int, default=5, help="Max results (default: 5).")
    p_poi.add_argument("--json", action="store_true", help="Output JSON.")

    p_route = sub.add_parser("route", parents=[sub_common], help="Plan a route to a landmark or tile coordinates.")
    p_route.add_argument("dest", nargs="+", help="Destination landmark name or 'x y [plane]'.")
    p_route.add_argument("--json", action="store_true", help="Output JSON.")

    p_tele = sub.add_parser("teleport-next", parents=[sub_common], help="Plan fastest multi-modal teleport/walk route using live inventory, equipment, and spellbook.")
    p_tele.add_argument("dest", nargs="+", help="Destination hub name or 'x,y[,p]' / 'x y [p]'.")
    p_tele.add_argument("--unlock", action="append", default=None, help="Unlocked travel networks (comma-separated or repeatable, e.g. fairy_rings,spirit_trees,gliders).")
    p_tele.add_argument("--no-home-tele", action="store_true", help="Disallow Lumbridge Home Teleport in route planning.")
    p_tele.add_argument("--json", action="store_true", help="Output JSON.")

    p_pn = sub.add_parser("portal-nexus-next", parents=[sub_common], help="Plan a read-only W330 Portal Nexus destination selection.")
    p_pn.add_argument("--dest", required=True, help="Portal Nexus destination name, alias, or landing tile X,Y[,P].")
    p_pn.add_argument("--json", action="store_true", help="Output JSON.")

    p_search = sub.add_parser("search", parents=[sub_common], help="Search the OSRS Atlas.")
    p_search.add_argument("query", nargs="+", help="Search query.")
    p_search.add_argument("--kind", default=None, help="Optional entity kind filter.")
    p_search.add_argument("--limit", type=int, default=10, help="Max results (default: 10).")
    p_search.add_argument("--json", action="store_true", help="Output JSON.")

    p_tile = sub.add_parser("tile", parents=[sub_common], help="Inspect a world tile (defaults to player's current tile).")
    p_tile.add_argument("coords", nargs="*", type=int, help="Optional: x y [plane].")
    p_tile.add_argument("--plane", type=int, default=None, help="Explicit plane override (0..3).")
    p_tile.add_argument("--json", action="store_true", help="Output JSON.")

    p_price = sub.add_parser("price", parents=[sub_common], help="Look up Grand Exchange price for an item.")
    p_price.add_argument("item", nargs="+", help="Item name or ID.")
    p_price.add_argument("--offline", action="store_true", help="Skip live network fetch; use cache/fallback only.")
    p_price.add_argument("--json", action="store_true", help="Output JSON.")

    p_alpha = sub.add_parser("alpha", parents=[sub_common], help="Scan live/offline GE flips, decanting, set packing, High Alch, processing & clue EV.")
    p_alpha.add_argument("--category", choices=list(ALPHA_CATEGORIES), default="all", help="Scanner category (default: all).")
    p_alpha.add_argument("--budget", type=int, default=15_000_000, help="Available GP budget for flip sizing (default: 15000000).")
    p_alpha.add_argument("--limit", type=int, default=10, help="Max results per category (default: 10).")
    p_alpha.add_argument("--offline", action="store_true", help="Use built-in offline mock market data (no network).")
    p_alpha.add_argument("--json", action="store_true", help="Output JSON.")

    p_serve = sub.add_parser("serve", parents=[sub_common], help="Run loopback-only HTTP JSON-RPC 2.0 server.")
    p_serve.add_argument("--host", default="127.0.0.1", help="Loopback bind host (default: 127.0.0.1).")
    p_serve.add_argument("--port", type=int, default=37810, help="Bind port (default: 37810).")

    sub.add_parser("mcp", parents=[sub_common], help="Run MCP JSON-RPC 2.0 stdio server.")

    return parser


def create_backend_from_args(
    ns: argparse.Namespace,
    *,
    backend_cls: Callable[..., Any] | None = None,
) -> Any:
    if backend_cls is None:
        from .backend import LiveBackend

        backend_cls = LiveBackend
    return backend_cls(
        mode=ns.mode,
        rpc_url=ns.rpc_url,
        trace_dir=ns.trace_dir,
        atlas_db=ns.atlas_db,
        wikisync=not ns.no_wikisync,
    )


def _emit_json(data: Any, *, compact: bool = False) -> None:
    if compact:
        print(json.dumps(data, separators=(",", ":")))
    else:
        print(json.dumps(data, indent=2))


def _parse_var_id_tokens(tokens: Sequence[str] | None, *, label: str) -> list[int]:
    ids: list[int] = []
    for raw in tokens or ():
        parts = str(raw).split(",")
        for part in parts:
            cleaned = part.strip()
            if not cleaned:
                raise ValueError(f"Empty ID in {label}: {raw!r}")
            try:
                vid = int(cleaned)
            except ValueError as exc:
                raise ValueError(f"Invalid integer ID in {label}: {cleaned!r}") from exc
            if vid < 0:
                raise ValueError(f"ID in {label} must be non-negative, got {vid}")
            ids.append(vid)
    return ids


def _fetch_snapshot_dict(backend: Any, *, compact: bool, fields: list[str] | None) -> dict[str, Any]:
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


def main(
    argv: Sequence[str] | None = None,
    *,
    backend: Any | None = None,
    backend_cls: Callable[..., Any] | None = None,
) -> int:
    parser = build_parser()
    ns = parser.parse_args(list(argv) if argv is not None else None)

    if ns.command == "shortcuts":
        print(format_shortcuts(max(1, ns.agility), as_json=ns.json))
        return 0

    if ns.command == "replay-npc":
        try:
            res = invoke_npc_replay(
                ns.trace_path,
                ns.target,
                radius=ns.radius,
                max_lines=ns.max_lines,
                backend=backend,
            )
        except (ValueError, OSError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if ns.json:
            _emit_json(res)
        else:
            print(format_npc_replay(res))
        return 0

    if ns.command == "alpha":
        try:
            res = invoke_alpha_scan(
                budget_gp=ns.budget,
                category=ns.category,
                offline=ns.offline,
                limit=ns.limit,
                backend=backend,
            )
        except (ValueError, OSError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if ns.json:
            _emit_json(res)
        else:
            print(format_alpha_scan(res))
        return 0

    active_backend = backend if backend is not None else create_backend_from_args(ns, backend_cls=backend_cls)
    try:
        cmd = ns.command

        if cmd == "status":
            compact = not ns.full
            fields = [f.strip() for f in ns.fields.split(",") if f.strip()] if ns.fields else None
            health = active_backend.health()
            snap = _fetch_snapshot_dict(active_backend, compact=compact, fields=fields)
            if ns.json:
                _emit_json({"health": health, "snapshot": snap}, compact=compact)
            else:
                print(format_health(health, snap))
            return 0

        if cmd == "look":
            print(
                render_frame(
                    active_backend,
                    radius_x=ns.radius_x,
                    radius_y=ns.radius_y,
                    color=not ns.no_color,
                )
            )
            return 0

        if cmd == "watch":
            return run_watch(
                active_backend,
                interval_ms=ns.interval_ms,
                color=not ns.no_color,
                radius_x=ns.radius_x,
                radius_y=ns.radius_y,
            )

        if cmd == "tui":
            return run_repl(active_backend, color=not ns.no_color)

        if cmd == "entities":
            try:
                tile = parse_tile_arg(ns.tile)
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            name_filter = ns.name if (ns.name is not None and ns.name.strip() != "") else None
            data = active_backend.entities(
                radius=ns.radius,
                name=name_filter,
                actionable=not ns.include_all,
                tile=tile,
                limit=ns.limit,
            )
            if ns.json:
                _emit_json(data)
            else:
                snap = snapshot_to_dict(active_backend.snapshot())
                px, py, _ = _extract_xy_plane(snap.get("player") or {})
                print(format_entities(data, player_xy=(px, py)))
            return 0

        if cmd == "wait":
            res = active_backend.wait_until(
                list(ns.until),
                timeout_s=ns.timeout,
                poll_interval_ms=ns.poll_ms,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_wait_result(res))
            return 0

        if cmd == "project":
            try:
                tiles = parse_tiles_list(ns.tiles)
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            res = active_backend.project_tiles(tiles)
            if ns.json:
                _emit_json(res)
            else:
                print(format_projections(res))
            return 0

        if cmd == "next-hop":
            dest = _parse_dest(" ".join(ns.dest))
            res = active_backend.next_hop(
                dest,
                lead_tiles=ns.lead,
                hop_tiles=ns.hop,
                arrive_radius=ns.arrive,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_next_hop(res))
            return 0

        if cmd == "player":
            res = active_backend.player_state()
            if ns.json:
                _emit_json(res)
            else:
                print(format_player_state(res))
            return 0

        if cmd == "dialogue":
            res = active_backend.dialogue_state()
            if ns.json:
                _emit_json(res)
            else:
                print(format_dialogue_state(res))
            return 0

        if cmd == "dialogue-next":
            res = active_backend.dialogue_next(
                choices=ns.choose,
                preset=ns.preset,
                cache_path=ns.cache_path,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_dialogue_next(res))
            return 0

        if cmd == "menu":
            res = active_backend.menu_state()
            if ns.json:
                _emit_json(res)
            else:
                print(format_menu_state(res))
            return 0

        if cmd == "varbits":
            res = active_backend.varbits(list(ns.ids))
            if ns.json:
                _emit_json(res)
            else:
                print(format_varbits(res))
            return 0

        if cmd == "vars":
            try:
                varbit_ids = _parse_var_id_tokens(ns.varbits, label="--varbits")
                varp_ids = _parse_var_id_tokens(ns.varps, label="--varps")
                if not varbit_ids and not varp_ids:
                    raise ValueError("vars requires at least one --varbits or --varps ID")
                res = active_backend.vars_state(varbits=varbit_ids, varps=varp_ids)
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            if ns.json:
                _emit_json(res)
            else:
                print(format_vars_state(res))
            return 0

        if cmd == "varbit-diffs":
            res = active_backend.varbit_diffs(since_tick=ns.since_tick, limit=ns.limit)
            if ns.json:
                _emit_json(res)
            else:
                print(format_varbit_diffs(res))
            return 0

        if cmd == "record":
            res = invoke_record_transcript(
                active_backend,
                duration_s=ns.duration,
                poll_interval_ms=ns.poll_ms,
                out_log=ns.out,
                out_jsonl=ns.jsonl,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_transcript_summary(res))
            return 0

        if cmd == "inventory":
            res = active_backend.inventory_state()
            if ns.json:
                _emit_json(res)
            else:
                print(format_inventory_state(res))
            return 0

        if cmd == "equipment":
            res = active_backend.equipment_state()
            if ns.json:
                _emit_json(res)
            else:
                print(format_equipment_state(res))
            return 0

        if cmd == "inv-next":
            res = active_backend.inv_next(
                op=ns.op,
                item=ns.item,
                target_item=ns.target,
                keep=ns.keep,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_inv_next(res))
            return 0

        if cmd == "object-next":
            res = active_backend.object_next(
                name=" ".join(ns.name),
                action=ns.action,
                stop_when_full=not ns.allow_full,
                max_distance=ns.max_dist,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_object_next(res))
            return 0

        if cmd == "ge":
            res = active_backend.ge_state()
            if ns.json:
                _emit_json(res)
            else:
                print(format_ge_state(res))
            return 0

        if cmd == "ge-next":
            res = active_backend.ge_next(
                action=ns.action,
                item=ns.item,
                qty=ns.qty,
                price=ns.price,
                slot=ns.slot,
                bump_pct=ns.bump,
                to_bank=not ns.to_inv,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_ge_next(res))
            return 0

        if cmd == "ge-batch":
            items: list[dict[str, Any]] = []
            try:
                if ns.file:
                    with open(ns.file, "r", encoding="utf-8") as fh:
                        items.extend(normalize_ge_batch_items(json.load(fh)))
                if ns.item:
                    for spec in ns.item:
                        items.append(parse_ge_batch_item(spec))
                if not items:
                    raise ValueError("ge-batch requires at least one --item or --file")
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            res = active_backend.ge_batch(
                items,
                to_bank=not ns.to_inv,
                default_bump_pct=ns.bump,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_ge_batch(res))
            return 0

        if cmd == "ge-reprice":
            res = active_backend.ge_reprice(offline=ns.offline, bump_pct=ns.bump)
            if ns.json:
                _emit_json(res)
            else:
                print(format_ge_reprice(res))
            return 0

        if cmd == "bank":
            res = active_backend.bank_state(name=ns.name)
            if ns.json:
                _emit_json(res)
            else:
                print(format_bank_state(res))
            return 0

        if cmd == "bank-next":
            res = active_backend.bank_next(
                action=ns.action,
                item=ns.item,
                qty=str(ns.qty),
                noted=ns.noted,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_bank_next(res))
            return 0

        if cmd == "bank-batch":
            bb_items: list[dict[str, Any]] = []
            try:
                if ns.file:
                    with open(ns.file, "r", encoding="utf-8") as fh:
                        bb_items.extend(normalize_bank_batch_items(json.load(fh)))
                if ns.item:
                    for spec in ns.item:
                        bb_items.append(parse_bank_batch_item(spec))
                if not bb_items:
                    raise ValueError("bank-batch requires at least one --item or --file")
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            res = active_backend.bank_batch(bb_items, deposit_first=not ns.no_deposit)
            if ns.json:
                _emit_json(res)
            else:
                print(format_bank_batch(res))
            return 0

        if cmd == "poh":
            res = active_backend.poh_state()
            if ns.json:
                _emit_json(res)
            else:
                print(format_poh_state(res))
            return 0

        if cmd == "poh-next":
            res = active_backend.poh_next(
                target=ns.target,
                prefer_visit_last=not ns.no_visit_last,
                require_altar=ns.altar,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_poh_next(res))
            return 0

        if cmd == "travel-ui":
            res = invoke_travel_ui(active_backend)
            if ns.json:
                _emit_json(res)
            else:
                print(format_travel_ui(res))
            return 0

        if cmd == "travel-ui-next":
            target = (ns.target or "").strip() or " ".join(ns.dest or []).strip()
            if not target:
                print("error: travel-ui-next requires --target <dest> or a positional destination", file=sys.stderr)
                return 2
            res = invoke_travel_ui_next(active_backend, target)
            if ns.json:
                _emit_json(res)
            else:
                print(format_travel_ui_next(res))
            return 0

        if cmd == "farming":
            res = invoke_farming_state(active_backend)
            if ns.json:
                _emit_json(res)
            else:
                print(format_farming_state(res))
            return 0

        if cmd == "farm-next":
            res = invoke_farm_next(active_backend, birdhouses=ns.birdhouses, seed=ns.seed)
            if ns.json:
                _emit_json(res)
            else:
                print(format_farm_next(res))
            return 0

        if cmd == "shop":
            res = invoke_shop_state(active_backend)
            if ns.json:
                _emit_json(res)
            else:
                print(format_shop_state(res))
            return 0

        if cmd == "shop-next":
            res = invoke_shop_next(active_backend, action=ns.action, item=ns.item, qty=ns.qty)
            if ns.json:
                _emit_json(res)
            else:
                print(format_shop_next(res))
            return 0

        if cmd == "clue":
            res = invoke_clue_state(active_backend)
            if ns.json:
                _emit_json(res)
            else:
                print(format_clue_state(res))
            return 0

        if cmd == "clue-next":
            res = invoke_clue_next(active_backend)
            if ns.json:
                _emit_json(res)
            else:
                print(format_clue_next(res))
            return 0

        if cmd == "modals":
            res = active_backend.ui_modals_state(world=ns.world)
            if ns.json:
                _emit_json(res)
            else:
                print(format_ui_modals(res))
            return 0

        if cmd == "quests":
            res = active_backend.quests_state(name=ns.name, state=ns.state)
            if ns.json:
                _emit_json(res)
            else:
                print(format_quests(res))
            return 0

        if cmd == "diaries":
            region_arg = ns.region if ns.region is not None else ns.region_pos
            try:
                res = active_backend.diaries_state(
                    region=region_arg,
                    tier=ns.tier,
                    include_done_tasks=bool(ns.all_tasks),
                    include_scroll=not bool(ns.no_scroll),
                )
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            if ns.json:
                _emit_json(res, compact=True)
            else:
                print(format_diaries(res))
            return 0

        if cmd == "quest-guide":
            res = active_backend.quest_guide(ns.name, all_steps=ns.all_steps)
            if ns.json:
                _emit_json(res, compact=True)
            else:
                print(json.dumps(res, indent=2))
            return 0

        if cmd == "combat":
            res = active_backend.combat_state()
            if ns.json:
                _emit_json(res)
            else:
                print(format_combat(res))
            return 0

        if cmd == "modal-next":
            res = active_backend.ui_modal_next(target_world=ns.world)
            if ns.json:
                _emit_json(res)
            else:
                print(format_ui_modal_next(res))
            return 0

        if cmd == "makex":
            res = active_backend.makex_state()
            if ns.json:
                _emit_json(res)
            else:
                print(format_makex_state(res))
            return 0

        if cmd == "makex-next":
            res = active_backend.makex_next(item=ns.item)
            if ns.json:
                _emit_json(res)
            else:
                print(format_makex_next(res))
            return 0

        if cmd == "spells":
            res = active_backend.spells_state()
            if ns.json:
                _emit_json(res)
            else:
                print(format_spells_state(res))
            return 0

        if cmd == "spell-next":
            res = active_backend.spell_next(
                spell=" ".join(ns.spell),
                target_item=ns.item,
                alch_slot=ns.alch_slot,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_spell_next(res))
            return 0

        if cmd == "prayer":
            res = active_backend.prayer_state()
            if ns.json:
                _emit_json(res)
            else:
                print(format_prayer_state(res))
            return 0

        if cmd == "prayer-next":
            res = active_backend.prayer_next(
                pray=ns.pray,
                quick=ns.quick,
                enable=not ns.off,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_prayer_next(res))
            return 0

        if cmd == "loot-next":
            res = active_backend.loot_next(
                min_value_gp=ns.min_gp,
                always_loot=ns.always,
                max_distance=ns.max_dist,
                live_prices=ns.live_prices,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_loot_next(res))
            return 0

        if cmd == "combat-next":
            res = active_backend.combat_next(
                target=ns.target,
                eat_hp=ns.eat_hp,
                eat_pct=ns.eat_pct,
                pray_below=ns.pray_below,
                protect=ns.protect,
                spec_at=ns.spec_at,
                max_distance=ns.max_dist,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_combat_next(res))
            return 0

        if cmd == "scorecard":
            res = invoke_scorecard(
                active_backend,
                duration_s=ns.duration,
                poll_interval_ms=ns.poll_ms,
                out_jsonl=ns.out,
                replay_dir=ns.replay_dir,
                target_npc=ns.target_npc,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_scorecard(res))
            return 0

        if cmd == "poi":
            query = " ".join(ns.query)
            pois = active_backend.nearest_poi(query, limit=ns.limit)
            if ns.json:
                _emit_json(pois)
            else:
                print(format_pois(pois))
            return 0

        if cmd == "route":
            dest = _parse_dest(" ".join(ns.dest))
            res = active_backend.plan_route(dest)
            if ns.json:
                _emit_json(res)
            else:
                print(format_route(res))
            return 0

        if cmd == "teleport-next":
            dest = _parse_dest(" ".join(ns.dest))
            unlocks: list[str] | None = None
            if ns.unlock:
                parsed_unlocks: list[str] = []
                for entry in ns.unlock:
                    parsed_unlocks.extend(u.strip() for u in str(entry).split(",") if u.strip())
                unlocks = parsed_unlocks or None
            res = active_backend.teleport_next(
                dest,
                unlocked_networks=unlocks,
                allow_home_tele=not ns.no_home_tele,
            )
            if ns.json:
                _emit_json(res)
            else:
                print(format_teleport_next(res))
            return 0

        if cmd == "portal-nexus-next":
            res = active_backend.portal_nexus_next(ns.dest)
            if ns.json:
                _emit_json(res)
            else:
                print(json.dumps(res, indent=2))
            return 0

        if cmd == "search":
            query = " ".join(ns.query)
            results = active_backend.search_atlas(query, kind=ns.kind, limit=ns.limit)
            if ns.json:
                _emit_json(results)
            else:
                print(format_search_results(results))
            return 0

        if cmd == "tile":
            coords = ns.coords or []
            if len(coords) == 0:
                snap = snapshot_to_dict(active_backend.snapshot())
                tx, ty, tp = _extract_xy_plane(snap.get("player") or {})
                plane = ns.plane if ns.plane is not None else tp
            elif len(coords) in (2, 3):
                tx, ty = coords[0], coords[1]
                plane = ns.plane if ns.plane is not None else (coords[2] if len(coords) == 3 else None)
            else:
                print("error: tile expects either no coordinates or `x y [plane]`", file=sys.stderr)
                return 2
            res = active_backend.inspect_tile(tx, ty, plane=plane)
            if ns.json:
                _emit_json(res)
            else:
                print(format_tile(res))
            return 0

        if cmd == "price":
            item = " ".join(ns.item)
            res = active_backend.ge_price(item, offline=ns.offline)
            if ns.json:
                _emit_json(res)
            else:
                print(format_ge_price(res))
            return 0

        if cmd == "serve":
            try:
                return serve_rpc(active_backend, host=ns.host, port=ns.port)
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2

        if cmd == "mcp":
            return run_mcp_stdio(active_backend)

        return 2
    finally:
        close = getattr(active_backend, "close", None)
        if callable(close):
            close()
