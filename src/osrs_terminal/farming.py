"""Strictly read-only Farming Patch (varbits 4771..4775) & Birdhouse (varps 1626..1629) planners (v0.3.9).

Python 3.12 stdlib only. Zero input injection, zero client mutation.
"""

from __future__ import annotations

from typing import Any

BIRDHOUSE_TIERS: tuple[str, ...] = (
    "Regular",
    "Oak",
    "Willow",
    "Teak",
    "Maple",
    "Mahogany",
    "Yew",
    "Magic",
    "Redwood",
)


# Herb order and state bands match SnapshotBuilder.decodeFarmingPatch.
_HERB_CROPS: tuple[str, ...] = (
    "guam",
    "marrentill",
    "tarromin",
    "harralander",
    "ranarr",
    "toadflax",
    "irit",
    "avantoe",
    "kwuarm",
    "snapdragon",
    "cadantine",
    "lantadyme",
    "dwarf_weed",
    "torstol",
)


def decode_farming_patch_raw(raw: int) -> dict[str, Any]:
    """Classify a raw farming patch varbit value (4771..4775) into canonical state & stage."""
    try:
        if isinstance(raw, bool):
            raise TypeError("farming patch raw must be an integer")
        v = int(raw)
    except (TypeError, ValueError, OverflowError):
        return {"state": "unknown", "stage": 0, "crop": ""}
    if v < 0 or v > 255:
        return {"state": "unknown", "stage": 0, "crop": ""}
    if v == 0:
        return {"state": "empty", "stage": 0, "crop": ""}
    if v <= 3:
        return {"state": "empty", "stage": v, "crop": "weeds"}
    if v <= 101:
        idx = (v - 4) // 7
        off = (v - 4) % 7
        crop = _HERB_CROPS[idx] if idx < len(_HERB_CROPS) else f"crop_{idx}"
        if off <= 3:
            return {"state": "growing", "stage": off, "crop": crop}
        return {"state": "ready", "stage": 4, "crop": crop}
    if v <= 127:
        return {"state": "growing", "stage": v - 102, "crop": f"crop_{v}"}
    if v <= 169:
        return {"state": "diseased", "stage": v - 128, "crop": ""}
    if v <= 191:
        return {"state": "dead", "stage": v - 170, "crop": ""}
    if v <= 203:
        return {"state": "diseased", "stage": v - 192, "crop": ""}
    return {"state": "dead", "stage": v - 204, "crop": ""}


def decode_birdhouse_varp(raw: int) -> dict[str, Any]:
    """Decode Fossil Island birdhouse varp (1626..1629) into state & wood tier."""
    v = int(raw)
    if v <= 0:
        return {"state": "empty", "tier": None}
    tier_idx = (v - 1) // 3
    tier = BIRDHOUSE_TIERS[tier_idx] if 0 <= tier_idx < len(BIRDHOUSE_TIERS) else f"Tier#{tier_idx}"
    rem = v % 3
    if rem == 1:
        return {"state": "built", "tier": tier}
    if rem == 2:
        return {"state": "seeded", "tier": tier}
    return {"state": "ready", "tier": tier}


def _inv_has(inventory: list[dict[str, Any]], needle: str) -> dict[str, Any] | None:
    low = needle.strip().lower()
    if not low:
        return None
    for it in inventory:
        if not isinstance(it, dict):
            continue
        if int(it.get("qty", it.get("quantity", 1)) or 0) <= 0:
            continue
        if low in str(it.get("name") or "").lower():
            return it
    return None


def _find_seed_in_inv(inventory: list[dict[str, Any]], preferred: str | None) -> dict[str, Any] | None:
    if preferred and preferred.strip():
        hit = _inv_has(inventory, preferred)
        if hit is not None:
            return hit
    for it in inventory:
        if not isinstance(it, dict):
            continue
        if int(it.get("qty", it.get("quantity", 1)) or 0) <= 0:
            continue
        name = str(it.get("name") or "").lower()
        if "seed" in name or "sapling" in name or "spore" in name:
            return it
    return None


def plan_farm_next(
    farming_state: dict[str, Any],
    inv_state: dict[str, Any] | None = None,
    *,
    seed: str | None = None,
    compost: str = "Ultracompost",
) -> dict[str, Any]:
    """Deterministic farming patch planner: harvest -> cure -> clear -> plant -> all_growing."""
    patches = [p for p in (farming_state.get("patches") or []) if isinstance(p, dict)]
    inventory = [
        it for it in ((inv_state or {}).get("inventory") or []) if isinstance(it, dict)
    ]
    if not patches:
        return {
            "status": "no_patches",
            "region_id": farming_state.get("region_id"),
            "patch": None,
            "recommended_wait": [],
        }

    # Priority 1: Harvest ready patches
    for p in patches:
        if str(p.get("state") or "").lower() == "ready":
            return {
                "status": "harvest",
                "region_id": farming_state.get("region_id"),
                "slot": p.get("slot"),
                "crop": p.get("crop"),
                "patch": dict(p),
                "recommended_wait": ["inv_delta", "xp_drop=Farming"],
            }

    # Priority 2: Cure diseased patches
    for p in patches:
        if str(p.get("state") or "").lower() == "diseased":
            cure_item = _inv_has(inventory, "plant cure") or _inv_has(inventory, "secateurs")
            return {
                "status": "cure",
                "region_id": farming_state.get("region_id"),
                "slot": p.get("slot"),
                "crop": p.get("crop"),
                "patch": dict(p),
                "has_cure": cure_item is not None,
                "cure_item": cure_item.get("name") if cure_item else "Plant cure",
                "recommended_wait": ["tick=+2"],
            }

    # Priority 3: Clear dead patches
    for p in patches:
        if str(p.get("state") or "").lower() == "dead":
            spade = _inv_has(inventory, "spade")
            return {
                "status": "clear",
                "region_id": farming_state.get("region_id"),
                "slot": p.get("slot"),
                "crop": p.get("crop"),
                "patch": dict(p),
                "has_spade": spade is not None,
                "recommended_wait": ["tick=+2"],
            }

    # Priority 4: Plant empty patches
    for p in patches:
        if str(p.get("state") or "").lower() == "empty":
            seed_item = _find_seed_in_inv(inventory, seed)
            comp_item = _inv_has(inventory, compost) or _inv_has(inventory, "compost")
            if inv_state is not None and seed_item is None:
                return {
                    "status": "need_seed",
                    "region_id": farming_state.get("region_id"),
                    "slot": p.get("slot"),
                    "requested_seed": seed,
                    "patch": dict(p),
                    "recommended_wait": [],
                }
            return {
                "status": "plant",
                "region_id": farming_state.get("region_id"),
                "slot": p.get("slot"),
                "seed": seed_item.get("name") if seed_item else (seed or "Seed"),
                "seed_slot": seed_item.get("slot") if seed_item else None,
                "seed_box": (seed_item.get("slot_box") or seed_item.get("box")) if seed_item else None,
                "has_compost": comp_item is not None,
                "compost": comp_item.get("name") if comp_item else compost,
                "patch": dict(p),
                "recommended_wait": ["inv_delta", "xp_drop=Farming"],
            }

    return {
        "status": "all_growing",
        "region_id": farming_state.get("region_id"),
        "growing_count": sum(1 for p in patches if str(p.get("state") or "").lower() == "growing"),
        "patch": None,
        "recommended_wait": [],
    }


def plan_birdhouse_next(
    farming_state: dict[str, Any],
    inv_state: dict[str, Any] | None = None,
    *,
    log: str | None = None,
    seed: str = "Barley seed",
) -> dict[str, Any]:
    """Deterministic Fossil Island birdhouse run planner: dismantle -> seed -> build -> all_seeded."""
    houses = [b for b in (farming_state.get("birdhouses") or []) if isinstance(b, dict)]
    inventory = [
        it for it in ((inv_state or {}).get("inventory") or []) if isinstance(it, dict)
    ]
    if not houses:
        return {"status": "no_birdhouses", "location": None, "recommended_wait": []}

    # Priority 1: Dismantle ready birdhouses
    for bh in houses:
        if str(bh.get("state") or "").lower() == "ready":
            return {
                "status": "dismantle_birdhouse",
                "location": bh.get("location"),
                "tier": bh.get("tier"),
                "birdhouse": dict(bh),
                "recommended_wait": ["inv_delta", "xp_drop=Hunter"],
            }

    # Priority 2: Fill built (unseeded) birdhouses with hops seeds
    for bh in houses:
        if str(bh.get("state") or "").lower() == "built":
            seed_it = _inv_has(inventory, seed) or _inv_has(inventory, "seed")
            return {
                "status": "seed_birdhouse",
                "location": bh.get("location"),
                "tier": bh.get("tier"),
                "seed": seed_it.get("name") if seed_it else seed,
                "has_seeds": (seed_it is not None and int(seed_it.get("qty", 1) or 0) >= 10),
                "birdhouse": dict(bh),
                "recommended_wait": ["inv_delta"],
            }

    # Priority 3: Build empty birdhouse spots
    for bh in houses:
        if str(bh.get("state") or "").lower() == "empty":
            prebuilt = _inv_has(inventory, "bird house")
            clockwork = _inv_has(inventory, "clockwork")
            log_it = _inv_has(inventory, log) if log else _inv_has(inventory, "logs")
            has_materials = prebuilt is not None or (clockwork is not None and log_it is not None)
            return {
                "status": "build_birdhouse",
                "location": bh.get("location"),
                "log": log_it.get("name") if log_it else (log or "Logs"),
                "prebuilt_birdhouse": prebuilt.get("name") if prebuilt else None,
                "has_materials": has_materials,
                "birdhouse": dict(bh),
                "recommended_wait": ["inv_delta", "xp_drop=Crafting"],
            }

    return {
        "status": "all_seeded",
        "seeded_count": sum(1 for b in houses if str(b.get("state") or "").lower() == "seeded"),
        "location": None,
        "recommended_wait": [],
    }
