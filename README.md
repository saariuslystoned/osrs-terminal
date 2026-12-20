# osrs-terminal

Strictly read-only terminal HUD, interactive REPL, CLI, localhost JSON-RPC 2.0 server, MCP stdio server, Watcher anomaly scorecard, RSProx-style diff-only tick recorder, NPC targeting replay engine, continuous-movement lookahead planner, fast-skip dialogue planner, inventory/skilling/bank-batch/Make-X/Anvil/Mould/GE-batch/W330-PoH/UI-modal/Quest-Travel-UI/Farming/Shop/Clue-Puzzle/spellbook/prayer/loot/combat/multi-modal teleport planners, and Java 11 RuneLite sideload plugin (`RuneLiteRpcPlugin` v0.3.9 with `SceneDeltaCache` & 100% zero-screenshot UI telemetry) for Old School RuneScape.

Zero external Python dependencies (Python 3.12 stdlib only).

## Live-Alongside-RuneLite Workflow (Works Immediately)

In `--mode auto` (default), `osrs-term` automatically connects to `RuneLiteRpcPlugin` if running, or falls back immediately to the live `RuneLite Development` trace (`freerunescape-traces/npc-target-*.jsonl`, tail-seeked near EOF), local WikiSync WebSocket (`127.0.0.1:37767..37776`), and local Atlas SQLite (`/tmp/freerunescape-atlas/atlas.sqlite`) with zero RuneLite restart required:

```bash
# Compact status (actionable entities only; pass --full for full scenery or --fields a,b,c)
./bin/osrs-term status --json
./bin/osrs-term status --fields tick,player,dialogue --json

# Single ANSI frame & live-refreshing terminal HUD
./bin/osrs-term look
./bin/osrs-term watch --interval-ms 600

# Interactive terminal REPL (osrs>)
./bin/osrs-term tui

# Fast scoped micro-commands (minimal payload, <15ms via warm serve/MCP)
./bin/osrs-term player --json
./bin/osrs-term dialogue --json
./bin/osrs-term menu --json
./bin/osrs-term varbits 62 107 --json

# Filtered entity search (actionable by default; --all includes static scenery)
./bin/osrs-term entities --name "sedridor" --radius 24 --json
./bin/osrs-term entities --tile 3222,3218,0 --json

# SSE-backed tolerant outcome waiter (first matching predicate wins)
./bin/osrs-term wait --until tile_within=3222,3218,0,1 --until dialogue --until chat="can't reach" --timeout 15 --json

# Continuous-movement lookahead (zero stop-and-go): plan next hop + pre-arrival wait + exact tile projection
./bin/osrs-term next-hop varrock --lead 5 --hop 12 --arrive 2 --json
./bin/osrs-term project 3222,3218 3222,3230 --json
./bin/osrs-term wait --until "dest_remaining<=5" --until combat --until dismissible --until stationary_ticks=2 --timeout 15 --json

# Watcher anomaly scorecard (+ moving_ratio / stop_and_go_gap + optional NPC encounter tracking) & replay capture
./bin/osrs-term scorecard --duration 10 --poll-ms 500 --target-npc "Archmage Sedridor" --out /tmp/scorecard.jsonl --replay-dir /tmp/replays --json

# Offline NPC targeting replay benchmark (compares ground-menu misses vs verified named-row selection)
./bin/osrs-term replay-npc tests/fixtures/basement_npc_replay.jsonl --target "Archmage Sedridor" --json

# Fast-skip dialogue planner (Space / 1..5 choice matching + quest presets + click-count cache)
./bin/osrs-term dialogue-next --preset rune_mysteries --json
./bin/osrs-term dialogue-next --choose "Yes" --choose "Tell me about" --cache-path ~/.cache/osrs-dialogue.json --json
./bin/osrs-term wait --until dialogue_advance --timeout 5 --json

# Inventory & skilling object planners (slot hitboxes, shift-drop/use-on batches, idle/XP-drop waits)
./bin/osrs-term inventory --json
./bin/osrs-term inv-next drop_all --keep "pickaxe" --keep "coins" --json
./bin/osrs-term inv-next use_on_batch --item "Vial of water" --target "Ranarr weed" --json
./bin/osrs-term inv-next eat --json
./bin/osrs-term object-next "copper" --action "Mine" --json
./bin/osrs-term wait --until "idle_ticks=2" --until "xp_drop=Mining" --until inv_full --timeout 15 --json

# Grand Exchange, Banking & Make-X planners (strictly read-only hitbox, draft verification & 8-slot/loadout batch state machines)
./bin/osrs-term ge --json
./bin/osrs-term ge-next buy --item "Dragon bones" --qty 200 --bump 5 --json
./bin/osrs-term ge-batch --item "Teleport to house:10" --item "Shark:50" --bump 10 --json
./bin/osrs-term bank --name "rune" --json
./bin/osrs-term bank-next withdraw --item "Dragon bones" --qty all --noted --json
./bin/osrs-term bank-batch --item "Teleport to house:10" --item "Shark:12" --json
./bin/osrs-term makex --json
./bin/osrs-term makex-next --json

# Live GE Market Alpha Scanner (flips, High Alch, potion decanting, armour set packing, processing & Clue EV)
./bin/osrs-term alpha --budget 15000000 --limit 10
./bin/osrs-term alpha --category decanting --json
./bin/osrs-term alpha --offline --json

# RSProx-style diff-only tick transcript recorder & live Varbit/Varp diff stream (v0.3.2)
./bin/osrs-term record --duration 30 --out /tmp/session.log --jsonl /tmp/session.jsonl --json
./bin/osrs-term varbit-diffs --since-tick 0 --limit 50 --json

# Spellbook/Alch, Prayer, GE-ranked Loot & Survival-First Combat planners (v0.3.3 — Alch-Questing & Alch-Agility)
./bin/osrs-term spells --json
./bin/osrs-term spell-next high_alch --item "Rune 2h" --alch-slot 11 --json
./bin/osrs-term prayer --json
./bin/osrs-term prayer-next --pray "Protect from Melee" --json
./bin/osrs-term loot-next --min-gp 500 --always "Mark of grace" --json
./bin/osrs-term combat-next --target "Sand Crab" --eat-pct 0.55 --protect melee --spec-at 50 --json

# Equipment, Sub-ms Multi-Modal Teleport Dijkstra & GE Reprice Advisor (v0.3.4)
./bin/osrs-term equipment --json
./bin/osrs-term teleport-next ardougne --unlock fairy_rings,spirit_trees --json
./bin/osrs-term ge-reprice --bump 5 --json

# W330 PoH Travel Hub, UI Modals, Quest Travel UIs, Farming/Birdhouses, NPC Shops & Clue/Puzzle Solver (v0.3.6–v0.3.9)
./bin/osrs-term poh --json
./bin/osrs-term poh-next --target "Ardougne" --json
./bin/osrs-term modals --world 330 --json
./bin/osrs-term modal-next --world 330 --json
./bin/osrs-term travel-ui --json
./bin/osrs-term travel-ui-next --target "DKR" --json
./bin/osrs-term farming --json
./bin/osrs-term farm-next --birdhouses --json
./bin/osrs-term shop --json
./bin/osrs-term shop-next --action buy --item "Feather" --qty 50 --json
./bin/osrs-term clue --json
./bin/osrs-term clue-next --json

# Loopback HTTP JSON-RPC 2.0 server (127.0.0.1:37810) & MCP stdio server (v0.3.9, 54 tools)
./bin/osrs-term serve --host 127.0.0.1 --port 37810
./bin/osrs-term mcp
```

### Additional Query Commands & Global Flags

```bash
./bin/osrs-term poi "bank"
./bin/osrs-term route grand_exchange
./bin/osrs-term search "lumbridge" --kind npc
./bin/osrs-term tile 3222 3218
./bin/osrs-term price "abyssal whip"
```

Global flags (accepted before or after subcommand):
- `--mode auto|rpc|live-trace|mock` (use `--mode mock` for zero-file offline testing)
- `--rpc-url URL`
- `--trace-dir PATH`
- `--atlas-db PATH`
- `--no-wikisync`

### `wait --until` Predicates

- `dest_remaining<=K` (pre-arrival lookahead: matches when `destination` is null or `dest_remaining <= K`)
- `tile_within=X,Y,P,R` (Chebyshev distance `<= R` on plane `P`)
- `plane_changed` / `plane=N` (player plane transitions, or reaches exact plane `0|1|2` via `plane_change` SSE)
- `dialogue` (dialogue opens or text/options change)
- `dialogue_advance` (SSE/poll wake as soon as `dialogue_hash`, `kind`, or `open` transitions, e.g. `please_wait` -> `continue`/`options`/`closed`)
- `menu` (right-click menu opens)
- `chat=<substr>` (case-insensitive new system message in `recent_chat`)
- `inv_delta` (inventory changes vs start)
- `inv_full` (inventory has zero free slots / 28 used)
- `inv_empty` (inventory has zero used slots)
- `bank_open` / `bank_closed` (bank interface opens or closes)
- `ge_open` / `ge_filled` (GE interface opens, or any GE offer fills / `qty_sold` increases)
- `makex_open` / `makex_closed` (Make-X widget group 270 opens or closes)
- `cutscene_end` / `poh_open` / `quest_scroll_open` (cutscene varbit `542` ends, W330 PoH interface `52`/`17`/`590` opens, or Quest Completed scroll `153` opens)
- `varbit_change` or `varbit_change=<id>` (any new live varbit/varp diff, or a specific `varbit_id`/`varp_id`)
- `idle_ticks=N` (player stationary & un-animated for `>= N` consecutive ticks)
- `xp_drop` or `xp_drop=<skill>` (new live XP drop, optionally filtered by skill name)
- `selection` (new `last_selection` receipt vs start)
- `combat` (combat started or new hitsplat applied)
- `dismissible` (random-event NPC offering `Dismiss` detected)
- `obstacle` (closed `Open` door within 2 tiles while stopped)
- `stationary_ticks=N` (player tile unchanged for `N` consecutive ticks)
- `tick=+N` (tick advances by `>= N`)

## Next-Restart `RuneLiteRpcPlugin` v0.3.9 Upgrade Path

`plugin/` contains the Java 11 Gradle RuneLite sideload plugin (`osrs-terminal-rpc-0.3.9.jar`) exposing live `ClientThread`-marshaled state over loopback HTTP + SSE (`127.0.0.1:37800..37809`, schema `osrs-terminal.rpc.v1`), backed by event-driven `SceneDeltaCache` (incremental spawn/despawn tracking skipping full `104x104` scene scans):

- `GET /v1/health`
- `GET /v1/snapshot` (includes `player.{dest_remaining,is_running,is_idle,idle_ticks,slayer}`, `inventory` with per-slot `slot_box`/`actions`/`name`, `shift_drop_enabled` (`varbit 5542`), `selected_widget`, `equipment` enriched with `slot_name`/`name`/`actions`/`slot_box`, `inventory_meta`, `active_tab`, `tabs`, `recent_xp_drops`, `recent_varbit_diffs`, `dialogue.{kind,widget_group,is_please_wait,continue_box,option_items,dialogue_hash}`, `makex`, `ui_modals.{in_cutscene,quest_scroll_open,welcome_open,world_switcher_open,poh_mode}`, `client_pointer`, `menu.entries[i].row_box`, `menu.first_entry`, `last_selection`, `recent_selections`, `window.{screen_origin,window_bounds,stretched_size,input_ready}`, `recent_chat`, `input_prompt`, `dismissible_npcs`, `combat.{in_combat,attackers,recent_hitsplats,special_attack_pct,special_attack_enabled,spec_orb_box,auto_retaliate}`)
- `GET /v1/inventory` (rich per-slot hitboxes/actions, `inventory_meta`, `active_tab`, `tabs`, `shift_drop_enabled`, `selected_widget`)
- `GET /v1/equipment` (worn equipment slots with `slot_name`, `name`, right-click teleport `actions`, `slot_box` from widget group `387`, plus `equipment_tab_open`/`equipment_tab_box`)
- `GET /v1/ge` (full 8-slot GE interface hitboxes, `buy_box`/`sell_box`, `collect_to_bank_box`/`collect_to_inv_box`/`slot_collect_boxes`, staged draft verification fields `setup.{selected_item_id,selected_item_name,offer_type,selected_slot,offer_qty,offer_price,guide_price,total_cost}` + unambiguous named control boxes, scroll-clipped stride-3 `search_results`, `input_prompt`, `inventory_coins`)
- `GET /v1/bank[?name=<substr>]` (bank open state, `withdraw_mode`/`withdraw_as_note`/`withdraw_x_value` (`varbit 3960`)/`active_bank_tab` (`varbit 4150`), bank `tabs` (`12:11`), `scroll_bounds`/`scroll_y`/`scroll_height`, dynamic `controls` hitboxes, visible viewport `visible_items`, `total_items`, `input_prompt`)
- `GET /v1/poh` (W330 PoH travel hub: `mode`, House Ad Board group `52` with `visit_last_box` & `hosts`, Portal Nexus group `17` hotkeys, Ornate Jewellery Box group `590` hotkeys)
- `GET /v1/travel-ui` (Quest Travel UIs & Minigame Teleport Tab: Fairy Rings group `398` + Travel Log `381` + varbits `3985..3987`, Spirit Trees / Adventure Log group `187`, Gnome Gliders group `138`, Charter Ships group `72`, Minigame Grouping tab groups `76`/`707`)
- `GET /v1/farming-state` (Farming patch varbits `4771..4775` decoded into `empty|growing|ready|diseased|dead` + Fossil Island birdhouse varps `1626..1629`)
- `GET /v1/shop` (NPC Shop group `300` / `300:16` stock, slot hitboxes, and `buy_mode`)
- `GET /v1/clue` (Treasure Trails Clue Scroll text `203`, 5x5 Sliding Puzzle Box `306` tiles + 25 hitboxes, and Clue Map `205`)
- `GET /v1/ui-modals[?world=N]` (`in_cutscene` via `varbit 542`, Quest Completed scroll group `153`, Welcome Screen group `378`, World Switcher group `69`)
- `GET /v1/makex` (Make-X widget group `270`, Smithing Anvil group `312`, and Jewellery Mould group `446`: `interface`, `bar_count`, `qty_mode`, `open`, `title`, numbered `items` with `is_default_space`/`bars_required`/`eligible` & bounds)
- `GET /v1/spells` (spellbook via varbit `4070`, `magic_level`/`magic_boosted`, `magic_tab_open`/`magic_tab_box`, `alch_cooldown_ticks`, and visible widget group `218` spell hitboxes)
- `GET /v1/prayer` (`prayer_points`/`prayer_max`, `prayer_tab_open`/`prayer_tab_box`, `quick_prayer_active`/`quick_prayer_orb_box`, `active_prayers`, and widget group `541` prayer hitboxes)
- `GET /v1/entities?radius=20&actionable=true&name=<substr>&tile=x,y,p&limit=64` (event-driven `SceneDeltaCache` returning `cache_hit` + `build_us` alongside `hull_points`, `in_viewport`, `is_moving`, `orientation`, `distance`, `pointer_in_hull`, `open_closed` door/gate verbs, and `ground_items[].ha_price`, sorted by ascending distance)
- `GET /v1/project?tiles=x1,y1;x2,y2` (exact `Perspective.localToMinimap` + `localToCanvas` projection for 1..32 tiles)
- `GET /v1/collision?radius=16`
- `GET /v1/player` (includes Slayer task varps `394`/`395`/`4067`), `GET /v1/dialogue`, `GET /v1/menu`, `GET /v1/varbits?ids=62,107`
- `GET /v1/varbit-diffs[?since_tick=N&limit=50]` (bounded ring buffer of live `onVarbitChanged` varbit/varp transitions)
- `GET /v1/events` (`text/event-stream` SSE for `tick`/`plane_change`/`xp_drop`/`makex`/`cutscene`/`varbit_diff`/`dialogue`/`menu`/`chat`/`inventory`/`ge` diffs)

To build and opt-in install `osrs-terminal-rpc-0.3.9.jar` for your **next** RuneLite Development restart (do not restart an active session until ready):

```bash
gradle -p plugin clean test jar
gradle -p plugin installDevSideload
```

On the next RuneLite launch, `RuneLiteRpcPlugin` writes `~/.runelite/osrs-terminal-rpc.json` (mode `0600`) with a fresh 32-byte hex bearer token, and `./bin/osrs-term` (`--mode auto`) upgrades automatically to `source="rpc"`.

## Security & Privacy Guarantees

- **Strictly read-only**: `GET`-only plugin, zero `menuAction`, zero `Robot`, zero input injection.
- **Loopback-only**: Both `RuneLiteRpcPlugin` (`127.0.0.1:37800..37809`) and `osrs-term serve` (`127.0.0.1:37810`) bind exclusively to loopback and reject non-localhost or blank `Origin` headers with `403`.
- **Token isolation**: Plugin bearer token stored atomically in a `0600` file and verified in constant time on all `/v1/*` routes.
- **Zero credential/account leakage**: Never reads credentials, tokens, `JX_*` env vars, or `credentials.properties`; WikiSync usernames and non-system chat channels are excluded by default.

## Open Dataset (`182,676` Turns)

Pair `osrs-terminal` with our open Apache-2.0 action-selection & trajectory dataset on Hugging Face: **[`freesilicon/osrs-agent-corpus`](https://huggingface.co/datasets/freesilicon/osrs-agent-corpus)** (includes a 1-command local scrubber + Hugging Face PR contributor CLI for `osrs-terminal`, [`osrs-player`](https://github.com/saariuslystoned/osrs-player), and zero-risk [`osrs-twin`](https://github.com/saariuslystoned/osrs-twin) trajectories).

## Verification

```bash
make test         # Run Python unit/integration tests + Gradle plugin tests & jar
make test-py      # PYTHONPATH=src python3 -m unittest discover -s tests -v
make test-plugin  # gradle -p plugin test jar
make live-check   # Read-only status + look against live RuneLite
```
