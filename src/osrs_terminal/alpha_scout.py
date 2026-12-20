"""Strictly read-only OSRS Market, Arbitrage, High-Alch, Decanting, Set-Packing & Clue-EV Scanner.

Uses cookie-free `prices.runescape.wiki/api/v1/osrs/{mapping,latest,5m,1h}` with a
120s in-memory TTL cache and deterministic offline mock fallback. Zero external deps,
zero credentials, zero game mutations.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

WIKI_PRICES_BASE = "https://prices.runescape.wiki/api/v1/osrs"
WIKI_ALPHA_USER_AGENT = "osrs-terminal-alpha-scout/0.3 (local research)"
CACHE_TTL_SEC = 120.0

VALID_CATEGORIES: frozenset[str] = frozenset(
    {"all", "flips", "high_alch", "decanting", "sets", "processing_and_clues"}
)

_POTION_DOSE_RE = re.compile(r"^(?P<base>.+?)\((?P<dose>[1-4])\)$")

# Module-level 120s TTL cache for live Wiki market snapshot
_MARKET_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}

# Major liquid OSRS GE item sets: (set_name, [exact component item names])
ITEM_SET_RECIPES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Dharok's armour set", ("Dharok's helm", "Dharok's platebody", "Dharok's platelegs", "Dharok's greataxe")),
    ("Ahrim's armour set", ("Ahrim's hood", "Ahrim's robetop", "Ahrim's robeskirt", "Ahrim's staff")),
    ("Karil's armour set", ("Karil's coif", "Karil's leathertop", "Karil's leatherskirt", "Karil's crossbow")),
    ("Guthan's armour set", ("Guthan's helm", "Guthan's platebody", "Guthan's chainskirt", "Guthan's warspear")),
    ("Verac's armour set", ("Verac's helm", "Verac's brassard", "Verac's plateskirt", "Verac's flail")),
    ("Torag's armour set", ("Torag's helm", "Torag's platebody", "Torag's platelegs", "Torag's hammers")),
    ("Dwarf cannon set", ("Cannon base", "Cannon stand", "Cannon barrels", "Cannon furnace")),
    ("Bandos armour set", ("Bandos chestplate", "Bandos tassets", "Bandos boots")),
    ("Armadyl armour set", ("Armadyl helmet", "Armadyl chestplate", "Armadyl chainskirt")),
    ("Ancestral robes set", ("Ancestral hat", "Ancestral robe top", "Ancestral robe bottom")),
    ("Justiciar armour set", ("Justiciar faceguard", "Justiciar chestguard", "Justiciar legguards")),
    ("Inquisitor's armour set", ("Inquisitor's great helm", "Inquisitor's hauberk", "Inquisitor's plateskirt")),
    ("Masori armour set", ("Masori mask", "Masori body", "Masori chaps")),
    ("Virtus armour set", ("Virtus mask", "Virtus robe top", "Virtus robe bottom")),
    ("Obsidian armour set", ("Obsidian helmet", "Obsidian platebody", "Obsidian platelegs")),
    ("Green dragonhide set", ("Green d'hide body", "Green d'hide chaps", "Green d'hide vambraces")),
    ("Blue dragonhide set", ("Blue d'hide body", "Blue d'hide chaps", "Blue d'hide vambraces")),
    ("Red dragonhide set", ("Red d'hide body", "Red d'hide chaps", "Red d'hide vambraces")),
    ("Black dragonhide set", ("Black d'hide body", "Black d'hide chaps", "Black d'hide vambraces")),
    ("Mystic set (blue)", ("Mystic hat", "Mystic robe top", "Mystic robe bottom", "Mystic gloves", "Mystic boots")),
    ("Mystic set (light)", ("Mystic hat (light)", "Mystic robe top (light)", "Mystic robe bottom (light)", "Mystic gloves (light)", "Mystic boots (light)")),
    ("Mystic set (dark)", ("Mystic hat (dark)", "Mystic robe top (dark)", "Mystic robe bottom (dark)", "Mystic gloves (dark)", "Mystic boots (dark)")),
    ("Rune armour set (lg)", ("Rune full helm", "Rune platebody", "Rune platelegs", "Rune kiteshield")),
    ("Adamant armour set (lg)", ("Adamant full helm", "Adamant platebody", "Adamant platelegs", "Adamant kiteshield")),
    ("Mithril armour set (lg)", ("Mithril full helm", "Mithril platebody", "Mithril platelegs", "Mithril kiteshield")),
)

# Fast processing recipes: (label, category_tag, inputs: [(name, qty)], gp_fee, output_name, output_qty, ops_per_hr, xp_note)
PROCESSING_RECIPES: tuple[tuple[str, str, tuple[tuple[str, int], ...], int, str, int, int, str], ...] = (
    ("Clean Ranarr weed", "herb_cleaning", (("Grimy ranarr weed", 1),), 0, "Ranarr weed", 1, 4500, "Herblore 33k XP/hr"),
    ("Clean Snapdragon", "herb_cleaning", (("Grimy snapdragon", 1),), 0, "Snapdragon", 1, 4500, "Herblore 52k XP/hr"),
    ("Clean Toadflax", "herb_cleaning", (("Grimy toadflax", 1),), 0, "Toadflax", 1, 4500, "Herblore 36k XP/hr"),
    ("Clean Avantoe", "herb_cleaning", (("Grimy avantoe", 1),), 0, "Avantoe", 1, 4500, "Herblore 45k XP/hr"),
    ("Clean Kwuarm", "herb_cleaning", (("Grimy kwuarm", 1),), 0, "Kwuarm", 1, 4500, "Herblore 50k XP/hr"),
    ("Clean Cadantine", "herb_cleaning", (("Grimy cadantine", 1),), 0, "Cadantine", 1, 4500, "Herblore 56k XP/hr"),
    ("Clean Torstol", "herb_cleaning", (("Grimy torstol", 1),), 0, "Torstol", 1, 4500, "Herblore 67k XP/hr"),
    ("Ranarr potion (unf)", "unf_potion", (("Ranarr weed", 1), ("Vial of water", 1)), 0, "Ranarr potion (unf)", 1, 2500, "Zero XP; Zahur 200gp instant opt"),
    ("Snapdragon potion (unf)", "unf_potion", (("Snapdragon", 1), ("Vial of water", 1)), 0, "Snapdragon potion (unf)", 1, 2500, "Zero XP; Zahur 200gp instant opt"),
    ("Toadflax potion (unf)", "unf_potion", (("Toadflax", 1), ("Vial of water", 1)), 0, "Toadflax potion (unf)", 1, 2500, "Zero XP; Zahur 200gp instant opt"),
    ("Avantoe potion (unf)", "unf_potion", (("Avantoe", 1), ("Vial of water", 1)), 0, "Avantoe potion (unf)", 1, 2500, "Zero XP; Zahur 200gp instant opt"),
    ("Plank Make (Mahogany)", "plank_make", (("Mahogany logs", 1), ("Astral rune", 2), ("Nature rune", 1)), 1050, "Mahogany plank", 1, 1800, "Magic 162k XP/hr (AFK)"),
    ("Plank Make (Teak)", "plank_make", (("Teak logs", 1), ("Astral rune", 2), ("Nature rune", 1)), 350, "Teak plank", 1, 1800, "Magic 162k XP/hr (AFK)"),
    ("Enchant Ring of dueling", "enchant", (("Emerald ring", 1), ("Cosmic rune", 1)), 0, "Ring of dueling(8)", 1, 1800, "Magic 66k XP/hr"),
    ("Enchant Games necklace", "enchant", (("Sapphire necklace", 1), ("Cosmic rune", 1)), 0, "Games necklace(8)", 1, 1800, "Magic 31k XP/hr"),
    ("Enchant Ring of recoil", "enchant", (("Sapphire ring", 1), ("Cosmic rune", 1)), 0, "Ring of recoil", 1, 1800, "Magic 31k XP/hr"),
    ("Fletch Amethyst darts", "fletch_darts", (("Amethyst dart tip", 1), ("Feather", 1)), 0, "Amethyst dart", 1, 12000, "Zero-time Fletching 250k+ XP/hr"),
    ("Fletch Dragon darts", "fletch_darts", (("Dragon dart tip", 1), ("Feather", 1)), 0, "Dragon dart", 1, 12000, "Zero-time Fletching 300k+ XP/hr"),
    ("Fletch Runite bolts", "fletch_bolts", (("Runite bolts (unf)", 1), ("Feather", 1)), 0, "Runite bolts", 1, 10000, "Zero-time Fletching 100k XP/hr"),
)


def ge_tax(sell_price: int, *, item_id: int | None = None) -> int:
    """Compute exact OSRS 2% GE convenience tax (0 for <50 GP or Old school bonds, capped at 5M GP)."""
    price = int(sell_price)
    if price < 50 or item_id == 13190:
        return 0
    return min(int(price * 0.02), 5_000_000)


def _http_get_json(endpoint: str, *, timeout: float = 10.0) -> Any:
    url = f"{WIKI_PRICES_BASE}/{endpoint.lstrip('/')}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": WIKI_ALPHA_USER_AGENT,
            "Accept": "application/json",
        },
        method="GET",
    )
    opener = urllib.request.build_opener()
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _index_market(
    mapping_list: list[dict[str, Any]],
    latest_raw: dict[str, Any],
    m5_raw: dict[str, Any],
    h1_raw: dict[str, Any],
    *,
    offline: bool,
    warning: str | None = None,
) -> dict[str, Any]:
    mapping: dict[int, dict[str, Any]] = {}
    by_name: dict[str, dict[str, Any]] = {}
    for entry in mapping_list:
        if not isinstance(entry, dict) or entry.get("id") is None:
            continue
        iid = int(entry["id"])
        rec = {
            "id": iid,
            "name": str(entry.get("name") or f"Item #{iid}"),
            "limit": int(entry.get("limit") or 0),
            "highalch": int(entry.get("highalch") or 0),
            "members": bool(entry.get("members", True)),
            "value": int(entry.get("value") or 0),
        }
        mapping[iid] = rec
        by_name[rec["name"].lower()] = rec

    def _int_dict(raw: dict[str, Any]) -> dict[int, dict[str, Any]]:
        out: dict[int, dict[str, Any]] = {}
        src = raw.get("data") if isinstance(raw, dict) and isinstance(raw.get("data"), dict) else raw
        if not isinstance(src, dict):
            return out
        for k, v in src.items():
            if isinstance(v, dict) and str(k).isdigit():
                out[int(k)] = v
        return out

    result: dict[str, Any] = {
        "offline": offline,
        "fetched_at_ms": int(time.time() * 1000),
        "mapping": mapping,
        "by_name": by_name,
        "latest": _int_dict(latest_raw),
        "m5": _int_dict(m5_raw),
        "h1": _int_dict(h1_raw),
    }
    if warning:
        result["warning"] = warning
    return result


def _build_mock_market(*, warning: str | None = None) -> dict[str, Any]:
    """Deterministic offline market fixture covering flips, high alch, decanting, sets, processing & clues."""
    items: list[tuple[int, str, int, int, bool, int, int, int, int]] = [
        # (id, name, limit, highalch, members, low, high, vol_1h_low, vol_1h_high)
        (561, "Nature rune", 18000, 108, False, 108, 114, 65000, 70000),
        (9075, "Astral rune", 18000, 30, True, 92, 98, 40000, 42000),
        (564, "Cosmic rune", 18000, 30, False, 140, 148, 30000, 32000),
        (314, "Feather", 30000, 1, False, 2, 3, 250000, 260000),
        (227, "Vial of water", 13000, 1, False, 4, 5, 180000, 190000),
        # Flips
        (4151, "Abyssal whip", 70, 72000, True, 1_450_000, 1_535_000, 420, 460),
        (536, "Dragon bones", 7500, 0, True, 2_550, 2_720, 32000, 34000),
        (2, "Cannonball", 11000, 3, True, 175, 190, 95000, 102000),
        (2363, "Runite bar", 10000, 3000, False, 12_100, 12_750, 14000, 15000),
        (565, "Blood rune", 25000, 240, True, 200, 214, 110000, 120000),
        # High Alch
        (1127, "Rune platebody", 70, 39000, False, 37_500, 38_100, 1800, 1950),
        (1135, "Green d'hide body", 125, 4680, False, 4_120, 4_250, 6200, 6500),
        (855, "Yew longbow", 18000, 768, True, 560, 585, 22000, 24000),
        (9245, "Onyx bolts (e)", 11000, 9000, True, 8_420, 8_560, 4500, 4800),
        # Potions (decanting arbitrage)
        (12625, "Stamina potion(4)", 2000, 120, True, 7_450, 7_680, 18000, 19000),
        (12627, "Stamina potion(3)", 2000, 90, True, 5_100, 5_280, 2200, 2400),
        (12629, "Stamina potion(2)", 2000, 60, True, 3_320, 3_460, 1400, 1500),
        (12631, "Stamina potion(1)", 2000, 30, True, 1_620, 1_710, 900, 980),
        (12695, "Super combat potion(4)", 2000, 210, True, 16_100, 16_600, 12000, 12800),
        (12697, "Super combat potion(3)", 2000, 160, True, 11_400, 11_750, 1500, 1600),
        (12699, "Super combat potion(2)", 2000, 105, True, 7_450, 7_700, 750, 800),
        (12701, "Super combat potion(1)", 2000, 55, True, 3_680, 3_820, 500, 540),
        (2434, "Prayer potion(4)", 2000, 114, True, 9_500, 9_800, 26000, 28000),
        (139, "Prayer potion(3)", 2000, 85, True, 6_650, 6_850, 3100, 3300),
        # Item sets + components (pack profit on Dharok's, unpack profit on Dwarf cannon)
        (12877, "Dharok's armour set", 8, 100000, True, 3_620_000, 3_780_000, 45, 52),
        (4716, "Dharok's helm", 15, 61800, True, 520_000, 535_000, 110, 120),
        (4720, "Dharok's platebody", 15, 168000, True, 1_120_000, 1_150_000, 130, 140),
        (4722, "Dharok's platelegs", 15, 165000, True, 1_050_000, 1_080_000, 125, 135),
        (4718, "Dharok's greataxe", 15, 120000, True, 810_000, 835_000, 140, 150),
        (12863, "Dwarf cannon set", 10, 0, True, 740_000, 765_000, 140, 155),
        (6, "Cannon base", 70, 112500, True, 198_000, 206_000, 260, 280),
        (8, "Cannon stand", 70, 112500, True, 195_000, 204_000, 250, 270),
        (10, "Cannon barrels", 70, 112500, True, 202_000, 211_000, 255, 275),
        (12, "Cannon furnace", 70, 112500, True, 199_000, 208_000, 245, 265),
        # Processing items
        (207, "Grimy ranarr weed", 11000, 15, True, 6_400, 6_520, 18000, 19000),
        (257, "Ranarr weed", 11000, 15, True, 6_680, 6_820, 15000, 16000),
        (99, "Ranarr potion (unf)", 10000, 15, True, 6_920, 7_090, 11000, 12000),
        (6332, "Mahogany logs", 13000, 180, True, 560, 585, 25000, 27000),
        (8782, "Mahogany plank", 13000, 900, True, 2_120, 2_210, 32000, 35000),
        (1639, "Emerald ring", 10000, 765, False, 1_020, 1_070, 4200, 4500),
        (2552, "Ring of dueling(8)", 10000, 765, True, 1_360, 1_430, 28000, 30000),
        (25853, "Amethyst dart tip", 11000, 150, True, 350, 365, 38000, 41000),
        (25849, "Amethyst dart", 11000, 150, True, 382, 398, 45000, 48000),
        # Clue / Impling EV items
        (11248, "Eclectic impling jar", 18000, 0, True, 3_650, 3_780, 42000, 45000),
        (11242, "Gourmet impling jar", 18000, 0, True, 2_350, 2_450, 22000, 24000),
        (2577, "Ranger boots", 8, 1200, True, 34_800_000, 35_400_000, 12, 15),
        (2579, "Wizard boots", 8, 1200, True, 240_000, 255_000, 25, 28),
        (12598, "Holy sandals", 8, 1200, True, 270_000, 285_000, 20, 24),
        (23389, "Spiked manacles", 8, 1200, True, 2_100_000, 2_200_000, 15, 18),
        (10394, "Flared trousers", 8, 1200, True, 5_800_000, 6_050_000, 6, 8),
        (3831, "Zamorak page 1", 5, 120, True, 18_000, 21_000, 80, 90),
        (2581, "Robin hood hat", 8, 450, True, 1_750_000, 1_820_000, 18, 22),
    ]

    now_sec = int(time.time())
    mapping_list: list[dict[str, Any]] = []
    latest_data: dict[str, Any] = {}
    m5_data: dict[str, Any] = {}
    h1_data: dict[str, Any] = {}

    for iid, name, limit, highalch, members, low, high, v_low, v_high in items:
        mapping_list.append(
            {"id": iid, "name": name, "limit": limit, "highalch": highalch, "members": members, "value": highalch}
        )
        sid = str(iid)
        latest_data[sid] = {"high": high, "low": low, "highTime": now_sec - 30, "lowTime": now_sec - 45}
        h1_data[sid] = {
            "avgHighPrice": high,
            "highPriceVolume": v_high,
            "avgLowPrice": low,
            "lowPriceVolume": v_low,
        }
        m5_data[sid] = {
            "avgHighPrice": high,
            "highPriceVolume": max(1, v_high // 12),
            "avgLowPrice": low,
            "lowPriceVolume": max(1, v_low // 12),
        }

    return _index_market(
        mapping_list,
        {"data": latest_data},
        {"data": m5_data},
        {"data": h1_data},
        offline=True,
        warning=warning,
    )


def fetch_wiki_market(offline: bool = False) -> dict[str, Any]:
    """Fetch & index `/mapping`, `/latest`, `/5m`, `/1h` from OSRS Wiki (120s TTL cache + offline fallback)."""
    if offline:
        return _build_mock_market()

    now = time.monotonic()
    cached = _MARKET_CACHE.get("data")
    if cached is not None and (now - float(_MARKET_CACHE.get("ts", 0.0))) <= CACHE_TTL_SEC:
        return cached

    try:
        mapping_list = _http_get_json("mapping", timeout=10.0)
        latest_raw = _http_get_json("latest", timeout=10.0)
        m5_raw = _http_get_json("5m", timeout=10.0)
        h1_raw = _http_get_json("1h", timeout=10.0)
        if not isinstance(mapping_list, list):
            raise ValueError("Unexpected /mapping payload")
        market = _index_market(mapping_list, latest_raw, m5_raw, h1_raw, offline=False)
        _MARKET_CACHE["ts"] = now
        _MARKET_CACHE["data"] = market
        return market
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return _build_mock_market(warning=f"Live Wiki market fetch failed ({exc}); using offline fixture")


def _item_prices(market: dict[str, Any], item_id: int) -> tuple[int, int, int, int, int]:
    """Return (low, high, vol_1h_low, vol_1h_high, vol_5m_total) with 1h sanity bounds."""
    lat = market["latest"].get(item_id) or {}
    h1 = market["h1"].get(item_id) or {}
    m5 = market["m5"].get(item_id) or {}

    raw_low = lat.get("low") or h1.get("avgLowPrice") or 0
    raw_high = lat.get("high") or h1.get("avgHighPrice") or 0
    low = int(raw_low) if isinstance(raw_low, (int, float)) and raw_low > 0 else 0
    high = int(raw_high) if isinstance(raw_high, (int, float)) and raw_high > 0 else 0

    avg_low = h1.get("avgLowPrice")
    avg_high = h1.get("avgHighPrice")
    if isinstance(avg_low, (int, float)) and avg_low > 0 and low > 0:
        # Clamp extreme single-trade dip outliers
        low = max(low, int(avg_low * 0.85))
    if isinstance(avg_high, (int, float)) and avg_high > 0 and high > 0:
        # Clamp extreme single-trade spike outliers
        high = min(high, int(avg_high * 1.15))

    v1_low = int(h1.get("lowPriceVolume") or 0)
    v1_high = int(h1.get("highPriceVolume") or 0)
    v5_tot = int(m5.get("lowPriceVolume") or 0) + int(m5.get("highPriceVolume") or 0)
    return low, high, v1_low, v1_high, v5_tot


def scan_flips(
    market: dict[str, Any],
    *,
    budget_gp: int = 15_000_000,
    min_vol_1h: int = 200,
    max_results: int = 15,
) -> list[dict[str, Any]]:
    """Find top liquid 8-slot GE flips after 2% GE tax."""
    budget = max(1, int(budget_gp))
    min_v = max(1, int(min_vol_1h))
    results: list[dict[str, Any]] = []

    for iid, meta in market["mapping"].items():
        low, high, v1_low, v1_high, v5_tot = _item_prices(market, iid)
        if low <= 0 or high <= low or low > budget:
            continue
        vol_1h = v1_low + v1_high
        if vol_1h < min_v or v1_low <= 0 or v1_high <= 0:
            continue

        # Require two-sided recent 5m or strong 1h balance to prevent dead-book traps
        m5 = market["m5"].get(iid) or {}
        m5_two_sided = int(m5.get("lowPriceVolume") or 0) > 0 and int(m5.get("highPriceVolume") or 0) > 0
        if not m5_two_sided and min(v1_low, v1_high) < max(50, min_v // 4):
            continue

        tax = ge_tax(high, item_id=iid)
        net_margin = high - low - tax
        if net_margin <= 0:
            continue

        # Filter obvious stale/unrealistic >35% spreads on low-price noise
        roi_pct = round((net_margin / low) * 100.0, 2)
        if roi_pct > 35.0:
            continue

        buy_limit = int(meta.get("limit") or 0)
        if buy_limit <= 0:
            buy_limit = min(500, max(10, min(v1_low, v1_high) // 2))
        qty_cap = min(buy_limit, budget // low)
        if qty_cap <= 0:
            continue

        capital_needed = qty_cap * low
        est_4h = net_margin * qty_cap
        # Conservative fill throughput per hour (<= 15% of smaller 1h side, capped by 4h buy limit)
        fills_per_hr = min(qty_cap, max(1, int(min(v1_low, v1_high) * 0.15)))
        est_gp_hr = net_margin * fills_per_hr
        liquidity_ok = m5_two_sided and min(v1_low, v1_high) >= max(20, min_v // 5)

        results.append(
            {
                "item_id": iid,
                "name": meta["name"],
                "buy_price": low,
                "sell_price": high,
                "ge_tax": tax,
                "profit_per_unit_gp": net_margin,
                "roi_pct": roi_pct,
                "est_gp_per_4h_limit": est_4h,
                "est_gp_per_hr": est_gp_hr,
                "capital_needed_gp": capital_needed,
                "volume_1h": vol_1h,
                "buy_limit_4h": buy_limit,
                "liquidity_ok": liquidity_ok,
                "notes": f"Buy {low:,} / Sell {high:,} (tax {tax:,}); qty={qty_cap:,}/4h, 5m_vol={v5_tot:,}",
            }
        )

    results.sort(key=lambda r: (r["liquidity_ok"], r["est_gp_per_4h_limit"], r["roi_pct"]), reverse=True)
    return results[: max(1, int(max_results))]


def scan_high_alch(
    market: dict[str, Any],
    *,
    min_vol_1h: int = 100,
    max_results: int = 15,
) -> list[dict[str, Any]]:
    """Find profitable High Alchemy items (`highalch - (buy_price + nature_rune) > 0`) at 1,200 casts/hr."""
    nat_low, nat_high, _, _, _ = _item_prices(market, 561)
    nat_price = nat_high or nat_low or 115
    alchs_per_hr = 1200
    min_v = max(1, int(min_vol_1h))
    results: list[dict[str, Any]] = []

    for iid, meta in market["mapping"].items():
        ha = int(meta.get("highalch") or 0)
        if ha <= nat_price:
            continue
        low, high, v1_low, v1_high, _ = _item_prices(market, iid)
        buy_price = high or low
        if buy_price <= 0:
            continue
        vol_1h = v1_low + v1_high
        if vol_1h < min_v:
            continue

        unit_cost = buy_price + nat_price
        profit = ha - unit_cost
        if profit <= 0:
            continue

        buy_limit = int(meta.get("limit") or 70)
        roi_pct = round((profit / unit_cost) * 100.0, 2)
        est_gp_hr = profit * alchs_per_hr
        cap_qty = min(buy_limit, alchs_per_hr)
        liquidity_ok = vol_1h >= max(min_v, 250) and buy_limit >= 70

        results.append(
            {
                "item_id": iid,
                "name": meta["name"],
                "buy_price": buy_price,
                "nature_rune_gp": nat_price,
                "high_alch_gp": ha,
                "profit_per_unit_gp": profit,
                "roi_pct": roi_pct,
                "est_gp_per_hr": est_gp_hr,
                "capital_needed_gp": unit_cost * cap_qty,
                "volume_1h": vol_1h,
                "buy_limit_4h": buy_limit,
                "liquidity_ok": liquidity_ok,
                "notes": f"Alch {ha:,} - ({buy_price:,} + {nat_price} nat) = +{profit:,}gp | 78k Magic XP/hr @ 1,200/hr",
            }
        )

    results.sort(key=lambda r: (r["liquidity_ok"], r["profit_per_unit_gp"], r["buy_limit_4h"]), reverse=True)
    return results[: max(1, int(max_results))]


def scan_decanting(
    market: dict[str, Any],
    *,
    min_vol_1h: int = 50,
    max_results: int = 15,
) -> list[dict[str, Any]]:
    """Find Bob Barter free instant GE potion decanting arbitrage: (1)/(2)/(3) -> (4) dose."""
    families: dict[str, dict[int, dict[str, Any]]] = {}
    for meta in market["mapping"].values():
        m = _POTION_DOSE_RE.match(meta["name"])
        if not m:
            continue
        base = m.group("base").strip()
        dose = int(m.group("dose"))
        families.setdefault(base, {})[dose] = meta

    min_v = max(1, int(min_vol_1h))
    results: list[dict[str, Any]] = []

    for base, dose_map in families.items():
        p4 = dose_map.get(4)
        if p4 is None:
            continue
        low4, high4, v4_low, v4_high, _ = _item_prices(market, p4["id"])
        sell_4 = high4 or low4
        vol4 = v4_low + v4_high
        if sell_4 <= 0 or vol4 < min_v:
            continue
        tax_4 = ge_tax(sell_4, item_id=p4["id"])

        for d in (3, 2, 1):
            pd = dose_map.get(d)
            if pd is None:
                continue
            low_d, high_d, vd_low, vd_high, _ = _item_prices(market, pd["id"])
            buy_d = low_d or high_d
            vol_d = vd_low + vd_high
            if buy_d <= 0 or vol_d < min_v:
                continue

            cost_per_4dose = (4.0 / d) * buy_d
            profit_4 = int(round(sell_4 - tax_4 - cost_per_4dose))
            if profit_4 <= 0:
                continue

            roi_pct = round((profit_4 / cost_per_4dose) * 100.0, 2)
            if roi_pct > 60.0:
                continue

            buy_limit = int(pd.get("limit") or 2000)
            max_4dose_per_4h = max(1, int((buy_limit * d) / 4))
            # Instant decanting at Bob Barter; throughput bounded by GE buy limit & 1h market volume
            hourly_4dose = min(max_4dose_per_4h, max(1, int(min((vol_d * d) / 4.0, vol4) * 0.25)))
            est_gp_hr = profit_4 * hourly_4dose
            capital_needed = int(round(buy_limit * buy_d))
            liquidity_ok = vol_d >= min_v and vol4 >= max(min_v, 200) and vd_low > 0 and v4_high > 0

            # Also compute instant-spread profit (buy at high_d, sell at low4) for transparency
            inst_profit = int(round((low4 or sell_4) - ge_tax(low4 or sell_4, item_id=p4["id"]) - (4.0 / d) * (high_d or buy_d)))

            results.append(
                {
                    "name": f"{base}({d}) -> (4)",
                    "source_item_id": pd["id"],
                    "target_item_id": p4["id"],
                    "dose": d,
                    "buy_dose_price": buy_d,
                    "sell_4dose_price": sell_4,
                    "ge_tax": tax_4,
                    "profit_per_unit_gp": profit_4,
                    "instant_profit_per_4dose_gp": inst_profit,
                    "roi_pct": roi_pct,
                    "est_gp_per_hr": est_gp_hr,
                    "capital_needed_gp": capital_needed,
                    "volume_1h": min(vol_d, vol4),
                    "buy_limit_4h": buy_limit,
                    "liquidity_ok": liquidity_ok,
                    "notes": f"Bob Barter instant decant: {4/d:.2f}x ({d}) @{buy_d:,} -> (4) @{sell_4:,} (tax {tax_4:,}; inst {inst_profit:+,}gp)",
                }
            )

    results.sort(key=lambda r: (r["liquidity_ok"], r["est_gp_per_hr"], r["profit_per_unit_gp"]), reverse=True)
    return results[: max(1, int(max_results))]


def scan_set_packing(
    market: dict[str, Any],
    *,
    min_vol_1h: int = 20,
    max_results: int = 15,
) -> list[dict[str, Any]]:
    """Find instant GE clerk item-set pack (parts->set) AND unpack (set->parts) arbitrage."""
    by_name = market["by_name"]
    min_v = max(1, int(min_vol_1h))
    results: list[dict[str, Any]] = []

    for set_name, part_names in ITEM_SET_RECIPES:
        set_meta = by_name.get(set_name.lower())
        if set_meta is None:
            continue
        parts_meta = [by_name.get(p.lower()) for p in part_names]
        if any(p is None for p in parts_meta):
            continue
        parts = [p for p in parts_meta if p is not None]

        set_low, set_high, sv_l, sv_h, _ = _item_prices(market, set_meta["id"])
        set_vol = sv_l + sv_h
        if set_low <= 0 or set_high <= 0:
            continue

        part_lows: list[int] = []
        part_highs: list[int] = []
        part_vols: list[int] = []
        part_limits: list[int] = []
        missing_price = False
        for pm in parts:
            pl, ph, pv_l, pv_h, _ = _item_prices(market, pm["id"])
            if pl <= 0 or ph <= 0:
                missing_price = True
                break
            part_lows.append(pl)
            part_highs.append(ph)
            part_vols.append(pv_l + pv_h)
            part_limits.append(int(pm.get("limit") or 8))
        if missing_price:
            continue

        min_comp_vol = min([set_vol] + part_vols)
        if min_comp_vol < max(5, min_v // 2):
            continue
        buy_limit = min([int(set_meta.get("limit") or 8)] + part_limits)
        liquidity_ok = min_comp_vol >= min_v

        # Direction 1: PACK (buy parts at low -> pack free at GE clerk -> sell set at high)
        sum_parts_buy = sum(part_lows)
        set_tax = ge_tax(set_high, item_id=set_meta["id"])
        pack_profit = set_high - set_tax - sum_parts_buy
        if pack_profit > 0:
            roi_pct = round((pack_profit / sum_parts_buy) * 100.0, 2)
            sets_per_hr = min(buy_limit, max(1, int(min_comp_vol * 0.25)))
            results.append(
                {
                    "name": f"{set_name} [PACK]",
                    "direction": "pack",
                    "set_item_id": set_meta["id"],
                    "parts_cost_gp": sum_parts_buy,
                    "set_price_gp": set_high,
                    "ge_tax": set_tax,
                    "profit_per_unit_gp": pack_profit,
                    "roi_pct": roi_pct,
                    "est_gp_per_hr": pack_profit * sets_per_hr,
                    "capital_needed_gp": sum_parts_buy * max(1, min(buy_limit, 4)),
                    "volume_1h": min_comp_vol,
                    "buy_limit_4h": buy_limit,
                    "liquidity_ok": liquidity_ok,
                    "notes": f"Buy {len(parts)} parts ({sum_parts_buy:,}gp) -> pack -> sell set ({set_high:,}gp, tax {set_tax:,})",
                }
            )

        # Direction 2: UNPACK (buy set at low -> unpack free at GE clerk -> sell parts at high)
        sum_parts_sell_net = sum(ph - ge_tax(ph, item_id=pm["id"]) for ph, pm in zip(part_highs, parts))
        parts_tax = sum(ge_tax(ph, item_id=pm["id"]) for ph, pm in zip(part_highs, parts))
        unpack_profit = sum_parts_sell_net - set_low
        if unpack_profit > 0:
            roi_pct = round((unpack_profit / set_low) * 100.0, 2)
            sets_per_hr = min(buy_limit, max(1, int(min_comp_vol * 0.25)))
            results.append(
                {
                    "name": f"{set_name} [UNPACK]",
                    "direction": "unpack",
                    "set_item_id": set_meta["id"],
                    "set_price_gp": set_low,
                    "parts_sell_net_gp": sum_parts_sell_net,
                    "ge_tax": parts_tax,
                    "profit_per_unit_gp": unpack_profit,
                    "roi_pct": roi_pct,
                    "est_gp_per_hr": unpack_profit * sets_per_hr,
                    "capital_needed_gp": set_low * max(1, min(buy_limit, 4)),
                    "volume_1h": min_comp_vol,
                    "buy_limit_4h": buy_limit,
                    "liquidity_ok": liquidity_ok,
                    "notes": f"Buy set ({set_low:,}gp) -> unpack -> sell {len(parts)} parts (net {sum_parts_sell_net:,}gp, tax {parts_tax:,})",
                }
            )

    results.sort(key=lambda r: (r["liquidity_ok"], r["est_gp_per_hr"], r["profit_per_unit_gp"]), reverse=True)
    return results[: max(1, int(max_results))]


def scan_processing_and_clues(market: dict[str, Any]) -> dict[str, Any]:
    """Scan fast processing spreads (herbs, unf, planks, enchant, darts/bolts) & Clue Scroll/Impling EV."""
    by_name = market["by_name"]
    processing: list[dict[str, Any]] = []

    for label, tag, inputs, gp_fee, out_name, out_qty, ops_per_hr, xp_note in PROCESSING_RECIPES:
        out_meta = by_name.get(out_name.lower())
        if out_meta is None:
            continue
        out_low, out_high, ov_l, ov_h, _ = _item_prices(market, out_meta["id"])
        sell_out = out_high or out_low
        out_vol = ov_l + ov_h
        if sell_out <= 0:
            continue

        total_cost = gp_fee
        min_vol = out_vol
        min_limit = int(out_meta.get("limit") or 10000)
        missing = False
        for in_name, in_qty in inputs:
            in_meta = by_name.get(in_name.lower())
            if in_meta is None:
                missing = True
                break
            in_low, in_high, iv_l, iv_h, _ = _item_prices(market, in_meta["id"])
            buy_in = in_low or in_high
            if buy_in <= 0:
                missing = True
                break
            total_cost += buy_in * in_qty
            min_vol = min(min_vol, iv_l + iv_h)
            lim = int(in_meta.get("limit") or 10000)
            if lim > 0:
                min_limit = min(min_limit, lim // max(1, in_qty))
        if missing or total_cost <= 0:
            continue

        tax = ge_tax(sell_out, item_id=out_meta["id"]) * out_qty
        profit = (sell_out * out_qty) - tax - total_cost
        roi_pct = round((profit / total_cost) * 100.0, 2)
        est_gp_hr = profit * ops_per_hr
        liquidity_ok = min_vol >= 200

        processing.append(
            {
                "name": label,
                "kind": tag,
                "cost_gp": total_cost,
                "sell_gp": sell_out * out_qty,
                "ge_tax": tax,
                "profit_per_unit_gp": profit,
                "roi_pct": roi_pct,
                "est_gp_per_hr": est_gp_hr,
                "capital_needed_gp": total_cost * min(min_limit, ops_per_hr),
                "volume_1h": min_vol,
                "buy_limit_4h": min_limit,
                "liquidity_ok": liquidity_ok,
                "notes": f"{ops_per_hr:,}/hr | {xp_note}",
            }
        )

    processing.sort(key=lambda r: (r["liquidity_ok"], r["est_gp_per_hr"]), reverse=True)

    # Clue Scroll & Impling EV (live Wiki unique prices + standard OSRS drop rates)
    def _mid_price(item_name: str, fallback: int) -> tuple[int, int]:
        meta = by_name.get(item_name.lower())
        if meta is None:
            return fallback, 0
        lo, hi, vl, vh, _ = _item_prices(market, meta["id"])
        px = int(round((lo + hi) / 2)) if (lo > 0 and hi > 0) else (hi or lo or fallback)
        return px, vl + vh

    eclectic_px, eclectic_vol = _mid_price("Eclectic impling jar", 3700)
    gourmet_px, gourmet_vol = _mid_price("Gourmet impling jar", 2400)
    ranger_px, _ = _mid_price("Ranger boots", 35_000_000)
    wizard_px, _ = _mid_price("Wizard boots", 250_000)
    sandals_px, _ = _mid_price("Holy sandals", 280_000)
    manacles_px, _ = _mid_price("Spiked manacles", 2_150_000)
    flared_px, _ = _mid_price("Flared trousers", 5_900_000)
    zam_page_px, _ = _mid_price("Zamorak page 1", 20_000)
    robin_px, _ = _mid_price("Robin hood hat", 1_800_000)

    # Medium clue via Eclectic implings (1/25 clue rate = 25 jars/clue; 4 boots @ ~1/283 per casket + ~42k base casket + ~18k jar loot)
    med_jars_cost = 25 * eclectic_px
    med_casket_ev = int(round((ranger_px + wizard_px + sandals_px + manacles_px) / 283.0)) + 42_000
    med_jar_junk_recovery = 18_000
    med_net_per_clue = med_casket_ev + med_jar_junk_recovery - med_jars_cost
    med_clues_hr = 14.0  # with W330 PoH + next-hop + dialogue-next
    med_gp_hr = int(round(med_net_per_clue * med_clues_hr))

    # Easy clue via Gourmet implings (1/25 clue rate; ~32k base casket + Flared trousers ~1/1404 + pages + ~10k jar recovery)
    easy_jars_cost = 25 * gourmet_px
    easy_casket_ev = int(round(flared_px / 1404.0)) + int(round(zam_page_px * 0.25)) + 32_000
    easy_jar_junk_recovery = 10_000
    easy_net_per_clue = easy_casket_ev + easy_jar_junk_recovery - easy_jars_cost
    easy_clues_hr = 20.0
    easy_gp_hr = int(round(easy_net_per_clue * easy_clues_hr))

    # Hard / Elite / Master casket EVs (self-sourced PvM/Slayer clues -> 0 jar cost)
    hard_casket_ev = 135_000 + int(round(robin_px / 1625.0)) + 15_000
    hard_clues_hr = 8.0
    elite_casket_ev = 285_000
    elite_clues_hr = 5.0
    master_casket_ev = 680_000
    master_clues_hr = 3.5

    rng_note = "RNG is server-side (unpredictable); true edge is faster clues/hr via W330 PoH + next-hop + dialogue-next"

    clues: list[dict[str, Any]] = [
        {
            "name": "Medium Clue (Eclectic impling)",
            "tier": "medium",
            "casket_ev_gp": med_casket_ev,
            "input_cost_gp": med_jars_cost,
            "profit_per_unit_gp": med_net_per_clue,
            "roi_pct": round((med_net_per_clue / max(1, med_jars_cost)) * 100.0, 2),
            "clues_per_hr": med_clues_hr,
            "est_gp_per_hr": med_gp_hr,
            "capital_needed_gp": int(med_jars_cost * med_clues_hr),
            "volume_1h": eclectic_vol,
            "buy_limit_4h": 18000,
            "liquidity_ok": eclectic_vol >= 500,
            "notes": f"25x Eclectic @{eclectic_px:,} ({med_jars_cost:,}gp) vs EV {med_casket_ev:,}gp (Ranger {ranger_px:,}gp @1/283); {rng_note}",
        },
        {
            "name": "Easy Clue (Gourmet impling)",
            "tier": "easy",
            "casket_ev_gp": easy_casket_ev,
            "input_cost_gp": easy_jars_cost,
            "profit_per_unit_gp": easy_net_per_clue,
            "roi_pct": round((easy_net_per_clue / max(1, easy_jars_cost)) * 100.0, 2),
            "clues_per_hr": easy_clues_hr,
            "est_gp_per_hr": easy_gp_hr,
            "capital_needed_gp": int(easy_jars_cost * easy_clues_hr),
            "volume_1h": gourmet_vol,
            "buy_limit_4h": 18000,
            "liquidity_ok": gourmet_vol >= 500,
            "notes": f"25x Gourmet @{gourmet_px:,} ({easy_jars_cost:,}gp) vs EV {easy_casket_ev:,}gp (Flared {flared_px:,}gp); {rng_note}",
        },
        {
            "name": "Hard Clue (PvM/Slayer drop)",
            "tier": "hard",
            "casket_ev_gp": hard_casket_ev,
            "input_cost_gp": 0,
            "profit_per_unit_gp": hard_casket_ev,
            "roi_pct": 100.0,
            "clues_per_hr": hard_clues_hr,
            "est_gp_per_hr": int(round(hard_casket_ev * hard_clues_hr)),
            "capital_needed_gp": 0,
            "volume_1h": 0,
            "buy_limit_4h": 0,
            "liquidity_ok": True,
            "notes": f"Self-sourced drop; ~{hard_casket_ev:,}gp EV @ {hard_clues_hr}/hr; {rng_note}",
        },
        {
            "name": "Elite Clue (PvM/Boss drop)",
            "tier": "elite",
            "casket_ev_gp": elite_casket_ev,
            "input_cost_gp": 0,
            "profit_per_unit_gp": elite_casket_ev,
            "roi_pct": 100.0,
            "clues_per_hr": elite_clues_hr,
            "est_gp_per_hr": int(round(elite_casket_ev * elite_clues_hr)),
            "capital_needed_gp": 0,
            "volume_1h": 0,
            "buy_limit_4h": 0,
            "liquidity_ok": True,
            "notes": f"Self-sourced drop; ~{elite_casket_ev:,}gp EV @ {elite_clues_hr}/hr; {rng_note}",
        },
        {
            "name": "Master Clue (Watson/Casket)",
            "tier": "master",
            "casket_ev_gp": master_casket_ev,
            "input_cost_gp": 0,
            "profit_per_unit_gp": master_casket_ev,
            "roi_pct": 100.0,
            "clues_per_hr": master_clues_hr,
            "est_gp_per_hr": int(round(master_casket_ev * master_clues_hr)),
            "capital_needed_gp": 0,
            "volume_1h": 0,
            "buy_limit_4h": 0,
            "liquidity_ok": True,
            "notes": f"Self-sourced/Watson; ~{master_casket_ev:,}gp EV @ {master_clues_hr}/hr; {rng_note}",
        },
    ]

    return {
        "processing": processing,
        "clues": clues,
        "rng_disclaimer": "All clue casket rolls are server-side RNG; edge comes strictly from EV/hr throughput (W330 PoH + next-hop + dialogue-next).",
    }


def run_alpha_scan(
    *,
    budget_gp: int = 15_000_000,
    category: str = "all",
    offline: bool = False,
    limit: int = 10,
) -> dict[str, Any]:
    """Run all (or one) OSRS Wiki market alpha scanners and return unified ranked report."""
    cat = str(category).strip().lower()
    if cat not in VALID_CATEGORIES:
        raise ValueError(f"Invalid alpha category {category!r}; expected one of {sorted(VALID_CATEGORIES)}")

    lim = max(1, min(int(limit), 50))
    budget = max(1, int(budget_gp))
    market = fetch_wiki_market(offline=offline)

    flips = scan_flips(market, budget_gp=budget, max_results=lim) if cat in ("all", "flips") else []
    high_alch = scan_high_alch(market, max_results=lim) if cat in ("all", "high_alch") else []
    decanting = scan_decanting(market, max_results=lim) if cat in ("all", "decanting") else []
    sets = scan_set_packing(market, max_results=lim) if cat in ("all", "sets") else []
    if cat in ("all", "processing_and_clues"):
        raw_pc = scan_processing_and_clues(market)
        proc_clues = {
            "processing": raw_pc["processing"][:lim],
            "clues": raw_pc["clues"],
            "rng_disclaimer": raw_pc["rng_disclaimer"],
        }
    else:
        proc_clues = {"processing": [], "clues": []}

    top_candidates: list[dict[str, Any]] = []
    for bucket_name, rows in (
        ("flips", flips[:3]),
        ("decanting", decanting[:3]),
        ("sets", sets[:3]),
        ("high_alch", high_alch[:3]),
        ("processing", proc_clues.get("processing", [])[:3]),
        ("clues", [c for c in proc_clues.get("clues", []) if c.get("est_gp_per_hr", 0) > 0][:2]),
    ):
        for row in rows:
            top_candidates.append(
                {
                    "category": bucket_name,
                    "name": row["name"],
                    "profit_per_unit_gp": row["profit_per_unit_gp"],
                    "roi_pct": row["roi_pct"],
                    "est_gp_per_hr": row["est_gp_per_hr"],
                    "capital_needed_gp": row["capital_needed_gp"],
                    "liquidity_ok": row["liquidity_ok"],
                }
            )
    top_candidates.sort(key=lambda item: (item["liquidity_ok"], item["est_gp_per_hr"]), reverse=True)

    report: dict[str, Any] = {
        "schema": "osrs-terminal.alpha.v1",
        "offline": bool(market["offline"]),
        "budget_gp": budget,
        "category": cat,
        "flips": flips,
        "high_alch": high_alch,
        "decanting": decanting,
        "sets": sets,
        "processing_and_clues": proc_clues,
        "top_summary": top_candidates[:lim],
    }
    if market.get("warning"):
        report["warning"] = market["warning"]
    return report
