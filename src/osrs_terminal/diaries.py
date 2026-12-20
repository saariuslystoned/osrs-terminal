"""Strictly read-only OSRS Achievement Diary state & task decoder.

Loads all 12 Achievement Diaries x 4 tiers (48 tiers, 492 individual tasks)
from ``data/achievement_diaries.json`` and evaluates live progress from a
single batch ``/v1/vars`` read (135 unique varbits + 23 unique varps = 158
combined IDs <= 256 cap). Zero client mutations; Python 3.12 stdlib only.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any

TIER_ORDER: tuple[str, ...] = ("easy", "medium", "hard", "elite")

REGION_ALIASES: dict[str, str] = {
    "ardougne": "ardougne",
    "ardy": "ardougne",
    "desert": "desert",
    "kharidian": "desert",
    "al kharid": "desert",
    "falador": "falador",
    "fally": "falador",
    "fremennik": "fremennik",
    "frem": "fremennik",
    "fremmy": "fremennik",
    "kandarin": "kandarin",
    "kand": "kandarin",
    "karamja": "karamja",
    "kourend": "kourend",
    "kebos": "kourend",
    "kourend & kebos": "kourend",
    "kourend and kebos": "kourend",
    "zeah": "kourend",
    "lumbridge": "lumbridge",
    "lumb": "lumbridge",
    "lumby": "lumbridge",
    "draynor": "lumbridge",
    "lumbridge & draynor": "lumbridge",
    "lumbridge and draynor": "lumbridge",
    "morytania": "morytania",
    "mory": "morytania",
    "varrock": "varrock",
    "western": "western",
    "western provinces": "western",
    "west": "western",
    "wilderness": "wilderness",
    "wildy": "wilderness",
}

_DATA_PATH = Path(__file__).resolve().parent / "data" / "achievement_diaries.json"


@functools.lru_cache(maxsize=1)
def load_diary_catalog() -> dict[str, dict[str, Any]]:
    """Load the verified 12-region, 48-tier, 492-task Achievement Diary catalog."""
    raw = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Invalid achievement_diaries.json: root must be a dict")
    return raw


def normalize_diary_region(region: str | None) -> str | None:
    """Resolve a region name or alias to its canonical key, or raise ValueError."""
    if region is None:
        return None
    cleaned = " ".join(region.strip().lower().replace("_", " ").replace("-", " ").split())
    if not cleaned:
        return None
    if cleaned in REGION_ALIASES:
        return REGION_ALIASES[cleaned]
    catalog = load_diary_catalog()
    for key, entry in catalog.items():
        name = str(entry.get("name") or "").lower()
        if cleaned == key or cleaned in name or key.startswith(cleaned):
            return key
    valid = ", ".join(sorted(catalog.keys()))
    raise ValueError(f"Unknown Achievement Diary region {region!r}. Valid regions: {valid}")


def normalize_diary_tier(tier: str | None) -> str | None:
    """Resolve a tier name ('easy', 'medium', 'hard', 'elite') or short alias."""
    if tier is None:
        return None
    cleaned = tier.strip().lower()
    if not cleaned:
        return None
    aliases = {"e": "easy", "med": "medium", "m": "medium", "h": "hard", "el": "elite"}
    resolved = aliases.get(cleaned, cleaned)
    if resolved not in TIER_ORDER:
        raise ValueError(f"Unknown Achievement Diary tier {tier!r}. Expected one of: {', '.join(TIER_ORDER)}")
    return resolved


def collect_diary_var_ids(
    *,
    region: str | None = None,
    tier: str | None = None,
) -> tuple[list[int], list[int]]:
    """Return sorted unique (varbit_ids, varp_ids) needed to evaluate the selected diaries."""
    catalog = load_diary_catalog()
    region_key = normalize_diary_region(region)
    tier_key = normalize_diary_tier(tier)

    regions = [region_key] if region_key is not None else list(catalog.keys())
    tiers = [tier_key] if tier_key is not None else list(TIER_ORDER)

    varbits: set[int] = set()
    varps: set[int] = set()
    for rk in regions:
        region_entry = catalog[rk]
        for tk in tiers:
            td = region_entry["tiers"][tk]
            varbits.add(int(td["complete_varbit"]))
            varbits.add(int(td["reward_varbit"]))
            for task in td["tasks"]:
                if "varp" in task:
                    varps.add(int(task["varp"]))
                elif "varbit" in task:
                    varbits.add(int(task["varbit"]))
    return sorted(varbits), sorted(varps)


def _as_int_map(raw: dict[Any, Any] | None) -> dict[int, int]:
    out: dict[int, int] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        try:
            out[int(k)] = int(v)
        except (TypeError, ValueError):
            continue
    return out


def evaluate_diaries(
    varbits: dict[Any, Any] | None,
    varps: dict[Any, Any] | None,
    *,
    region: str | None = None,
    tier: str | None = None,
    include_done_tasks: bool = False,
    include_not_started_tasks: bool = False,
) -> dict[str, Any]:
    """Decode Achievement Diary tier & task completion from raw varbit/varp maps."""
    catalog = load_diary_catalog()
    region_key = normalize_diary_region(region)
    tier_key = normalize_diary_tier(tier)

    vb_map = _as_int_map(varbits)
    vp_map = _as_int_map(varps)

    regions = [region_key] if region_key is not None else list(catalog.keys())
    tiers = [tier_key] if tier_key is not None else list(TIER_ORDER)
    filtered = region_key is not None or tier_key is not None

    diaries_out: dict[str, dict[str, Any]] = {}
    total_tiers = 0
    tiers_completed = 0
    tiers_claimed = 0
    tiers_claimable: list[str] = []
    tiers_in_progress: list[str] = []
    completed_tiers: list[str] = []
    total_tasks = 0
    total_tasks_done = 0

    for rk in regions:
        region_entry = catalog[rk]
        tiers_out: dict[str, dict[str, Any]] = {}
        for tk in tiers:
            td = region_entry["tiers"][tk]
            complete_vb = int(td["complete_varbit"])
            complete_min = int(td.get("complete_min", 1))
            reward_vb = int(td["reward_varbit"])

            done_tasks: list[str] = []
            remaining_tasks: list[str] = []
            for task in td["tasks"]:
                label = str(task["label"])
                if "varp" in task:
                    vp_val = vp_map.get(int(task["varp"]), 0)
                    is_done = bool((vp_val >> int(task["bit"])) & 1)
                else:
                    vb_val = vb_map.get(int(task["varbit"]), 0)
                    is_done = vb_val >= int(task.get("min_done", 1))
                if is_done:
                    done_tasks.append(label)
                else:
                    remaining_tasks.append(label)

            n_total = len(td["tasks"])
            n_done = len(done_tasks)
            vb_complete = vb_map.get(complete_vb, 0) >= complete_min
            reward_claimed = vb_map.get(reward_vb, 0) >= 1
            complete = bool(vb_complete or reward_claimed or (n_total > 0 and n_done == n_total))
            if complete:
                # If the completion varbit says done, trust completion even if individual bits differ.
                if n_done < n_total and vb_complete:
                    n_done = n_total
                    remaining_tasks = []

            if reward_claimed:
                status = "claimed"
            elif complete:
                status = "claim_reward"
            elif n_done > 0:
                status = "in_progress"
            else:
                status = "not_started"

            total_tiers += 1
            total_tasks += n_total
            total_tasks_done += n_done
            tier_tag = f"{rk}:{tk}"
            if complete:
                tiers_completed += 1
                completed_tiers.append(tier_tag)
                if reward_claimed:
                    tiers_claimed += 1
                else:
                    tiers_claimable.append(tier_tag)
            elif status == "in_progress":
                tiers_in_progress.append(f"{tier_tag}({n_done}/{n_total})")

            entry_out: dict[str, Any] = {
                "status": status,
                "complete": complete,
                "reward_claimed": reward_claimed,
                "tasks_done": n_done,
                "tasks_total": n_total,
            }
            if remaining_tasks and (filtered or status == "in_progress" or include_not_started_tasks):
                entry_out["remaining_tasks"] = remaining_tasks
            if include_done_tasks:
                entry_out["done_tasks"] = done_tasks
            tiers_out[tk] = entry_out

        diaries_out[rk] = {
            "name": str(region_entry["name"]),
            "tiers": tiers_out,
        }

    return {
        "summary": {
            "tiers_completed": tiers_completed,
            "tiers_claimed": tiers_claimed,
            "tiers_total": total_tiers,
            "tasks_done": total_tasks_done,
            "tasks_total": total_tasks,
            "completed_tiers": completed_tiers,
            "claim_reward_tiers": tiers_claimable,
            "in_progress_tiers": tiers_in_progress,
        },
        "diaries": diaries_out,
    }


def format_diaries(res: dict[str, Any]) -> str:
    """Render a compact human-readable Achievement Diary summary."""
    summary = res.get("summary") if isinstance(res.get("summary"), dict) else {}
    lines = [
        f"Achievement Diaries (source={res.get('source', 'unknown')} tick={res.get('tick', 0)} "
        f"logged_in={bool(res.get('logged_in'))}): "
        f"{summary.get('tiers_completed', 0)}/{summary.get('tiers_total', 0)} tiers "
        f"({summary.get('tiers_claimed', 0)} claimed), "
        f"{summary.get('tasks_done', 0)}/{summary.get('tasks_total', 0)} tasks"
    ]
    claimable = summary.get("claim_reward_tiers") or []
    if claimable:
        lines.append(f"  CLAIM REWARD: {', '.join(str(x) for x in claimable)}")

    diaries = res.get("diaries") if isinstance(res.get("diaries"), dict) else {}
    for rk, rdata in diaries.items():
        if not isinstance(rdata, dict):
            continue
        rname = str(rdata.get("name") or rk)
        tiers = rdata.get("tiers") if isinstance(rdata.get("tiers"), dict) else {}
        tier_parts: list[str] = []
        rem_lines: list[str] = []
        for tk in TIER_ORDER:
            td = tiers.get(tk)
            if not isinstance(td, dict):
                continue
            st = str(td.get("status") or "not_started")
            done = int(td.get("tasks_done", 0) or 0)
            tot = int(td.get("tasks_total", 0) or 0)
            if st == "claimed":
                badge = "DONE"
            elif st == "claim_reward":
                badge = "CLAIM!"
            else:
                badge = f"{done}/{tot}"
            tier_parts.append(f"{tk}={badge}")
            rem = td.get("remaining_tasks") or []
            if rem:
                rem_lines.append(f"    {tk} remaining ({len(rem)}): {', '.join(str(x) for x in rem)}")
        if tier_parts:
            lines.append(f"  {rname}: " + " | ".join(tier_parts))
            lines.extend(rem_lines)

    scroll = res.get("scroll") if isinstance(res.get("scroll"), dict) else None
    if scroll and scroll.get("open"):
        title = str(scroll.get("title") or "").strip()
        lines.append(f"  Open Scroll: {title or '(untitled)'}")
        for sline in (scroll.get("lines") or [])[:30]:
            lines.append(f"    | {sline}")
    return "\n".join(lines)
