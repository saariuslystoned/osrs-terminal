"""Read-only, varbit/varp-indexed quest step guides.

This module deliberately contains no RuneLite input or mutation APIs.  It is
also usable without a backend, which makes the registry and stage selection
easy to test against captured RPC-shaped dictionaries.
"""

from __future__ import annotations

import difflib
import re
from typing import Any


def _stage(
    min_val: int,
    max_val: int,
    step: str,
    next_step: str | None,
    target_npc: str | None = None,
    target_tile: list[int] | None = None,
    dialogue_options: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "min_val": min_val,
        "max_val": max_val,
        "step": step,
        "next_step": next_step,
        "target_npc": target_npc,
        "target_tile": target_tile,
        "dialogue_options": dialogue_options or [],
    }


def _quest(
    name: str,
    *,
    aliases: list[str],
    varp_id: int | None = None,
    varbit_id: int | None = None,
    complete_value: int = 1,
    preflight_items: list[str] | None = None,
    combat_notes: str = "",
    stages: list[dict[str, Any]],
) -> dict[str, Any]:
    if (varp_id is None) == (varbit_id is None):
        raise ValueError(f"{name}: exactly one of varp_id or varbit_id is required")
    return {
        "name": name,
        "aliases": aliases,
        "varp_id": varp_id,
        "varbit_id": varbit_id,
        "complete_value": complete_value,
        "preflight_items": preflight_items or [],
        "combat_notes": combat_notes,
        "stages": stages,
    }


# Quest progress IDs are the client-side quest variables used by the OSRS
# quest journal.  Stage ranges are intentionally conservative: an unrecognised
# value still produces a useful pointer instead of pretending to know a step.
QUEST_REGISTRY: dict[str, dict[str, Any]] = {
    "The Grand Tree": _quest("The Grand Tree", aliases=["grand tree", "gt"], varp_id=150, complete_value=4, preflight_items=["Coins", "Antipoison"], combat_notes="Black demon: use the Grand Tree tunnel safespot; safespot_tile=[2483, 9891, 0].", stages=[_stage(0, 0, "Start the quest with King Narnode Shareen.", "Speak to the King.", "King Narnode Shareen", [2468, 3506, 0], ["Yes.", "What is the problem?"]), _stage(1, 3, "Investigate the Grand Tree and rescue the tree spirit.", "Enter the Grand Tree.", "King Narnode Shareen", [2468, 3506, 0], ["Yes.", "I will help."]), _stage(4, 4, "Quest complete.", None)]),
    "Druidic Ritual": _quest("Druidic Ritual", aliases=["druid ritual"], varp_id=80, complete_value=1, preflight_items=["Raw beef", "Raw rat meat", "Raw bear meat", "Raw chicken"], stages=[_stage(0, 0, "Speak to Kaqemeex north of Taverley.", "Collect the four raw meats.", "Kaqemeex", [2935, 3485, 0]), _stage(1, 1, "Enchant the meats at the Cauldron of Thunder.", "Return to Kaqemeex.", "Kaqemeex", [2935, 3485, 0])]),
    "Client of Kourend": _quest("Client of Kourend", aliases=["client kourend", "client"], varp_id=5618, complete_value=4, preflight_items=["Coins"], stages=[_stage(0, 0, "Speak with Veos in Port Piscarilius.", "Travel to Great Kourend.", "Veos", [1824, 3690, 0]), _stage(1, 3, "Deliver Veos's package and gather the five house signatures.", "Return to Veos.", "Veos", [1824, 3690, 0]), _stage(4, 4, "Quest complete.", None)]),
    "Priest in Peril": _quest("Priest in Peril", aliases=["priest peril"], varp_id=302, complete_value=1, preflight_items=["Bucket", "Coins"], stages=[_stage(0, 0, "Speak to King Roald in Varrock.", "Investigate the temple gate.", "King Roald", [3307, 3475, 0]), _stage(1, 1, "Rescue Drezel and open the Morytania gate.", "Speak to Drezel.", "Drezel", [3435, 3485, 0])]),
    "Nature Spirit": _quest("Nature Spirit", aliases=["nature spirit"], varp_id=307, complete_value=8, preflight_items=["Silver sickle (b)", "Ghostspeak amulet", "Bucket"], combat_notes="Ghasts are weak but drain stats; bring food and protect against melee if needed.", stages=[_stage(0, 0, "Meet Drezel and enter Mort Myre.", "Speak to Filliman Tarlock.", "Filliman Tarlock", [3441, 3337, 0]), _stage(1, 7, "Charge the silver sickle and restore Filliman's spirit.", "Return to Filliman.", "Filliman Tarlock", [3441, 3337, 0]), _stage(8, 8, "Quest complete.", None)]),
    "Monkey Madness I": _quest("Monkey Madness I", aliases=["monkey madness", "mm1"], varp_id=365, complete_value=5, preflight_items=["Anti-poison", "Food", "Teleport"], combat_notes="Demon fight is avoidable with the gnome stronghold safespot; use Protect from Melee when exposed.", stages=[_stage(0, 0, "Speak to King Narnode and investigate the glider crash.", "Find Garkor on Ape Atoll.", "King Narnode Shareen", [2468, 3492, 0]), _stage(1, 4, "Complete the Ape Atoll rescue and sabotage.", "Return to King Narnode.", "King Narnode Shareen", [2468, 3492, 0]), _stage(5, 5, "Quest complete.", None)]),
    "Lost City": _quest("Lost City", aliases=["lost city zanaris"], varp_id=147, complete_value=4, preflight_items=["Axe", "Knife", "Raw chicken"], combat_notes="Tree spirit can be safespotted from the nearby mushroom/obstacle; bring food for the final fight.", stages=[_stage(0, 0, "Find the leprechaun and enter the dense forest.", "Talk to the tree spirit.", "Tree spirit", [3195, 3169, 0]), _stage(1, 3, "Defeat the tree spirit and enter Zanaris.", "Use the Dramen staff on the shed door.", "Tree spirit", [3195, 3169, 0]), _stage(4, 4, "Quest complete.", None)]),
    "Fairytale I - Growing Pains": _quest("Fairytale I - Growing Pains", aliases=["fairytale i", "fairy tale i", "growing pains"], varp_id=180, complete_value=5, preflight_items=["Secateurs", "Supercompost", "Dramen staff"], combat_notes="Tanglefoot is weak to ranged; its final room has a safe corner.", stages=[_stage(0, 0, "Speak to Martin the Master Gardener.", "Investigate the diseased crops.", "Martin the Master Gardener", [3052, 3310, 0]), _stage(1, 4, "Cure the queen and defeat Tanglefoot.", "Return to Martin.", "Fairy Godfather", [2585, 3225, 0]), _stage(5, 5, "Quest complete.", None)]),
    "Fairytale II - Cure a Queen": _quest("Fairytale II - Cure a Queen", aliases=["fairytale ii", "fairy tale ii", "cure a queen"], varbit_id=100, complete_value=6, preflight_items=["Magic secateurs", "Rake", "Spade"], stages=[_stage(0, 0, "Speak to the Fairy Godfather in Zanaris.", "Collect the queen's cure ingredients.", "Fairy Godfather", [2585, 3225, 0]), _stage(1, 5, "Prepare the cure and restore the Fairy Queen.", "Return to the Fairy Godfather.", "Fairy Godfather", [2585, 3225, 0]), _stage(6, 6, "Quest complete.", None)]),
    "Dwarf Cannon": _quest("Dwarf Cannon", aliases=["dwarf cannon"], varp_id=69, complete_value=3, preflight_items=["Coins", "Hammer"], stages=[_stage(0, 0, "Speak to Captain Lawgof south of the Fishing Guild.", "Repair the fence and cannon.", "Captain Lawgof", [2560, 3444, 0]), _stage(1, 2, "Recover the cannon parts and set up the multicannon.", "Return to Captain Lawgof.", "Captain Lawgof", [2560, 3444, 0]), _stage(3, 3, "Quest complete.", None)]),
    "Plague City": _quest("Plague City", aliases=["plague city"], varp_id=165, complete_value=10, preflight_items=["Rope", "Spade", "Picture"], stages=[_stage(0, 0, "Speak to Edmond in west Ardougne.", "Help search for Elena.", "Edmond", [2564, 3334, 0]), _stage(1, 9, "Enter the plague house and rescue Elena.", "Return to Edmond.", "Edmond", [2564, 3334, 0]), _stage(10, 10, "Quest complete.", None)]),
    "Biohazard": _quest("Biohazard", aliases=["bio hazard"], varp_id=68, complete_value=3, preflight_items=["Plague sample", "Dwellberries", "Rope"], stages=[_stage(0, 0, "Speak to Elena in the Ardougne castle.", "Deliver the plague sample.", "Elena", [2569, 3335, 0]), _stage(1, 2, "Distribute the plague cure and escape the mourners.", "Return to Elena.", "Elena", [2569, 3335, 0]), _stage(3, 3, "Quest complete.", None)]),
    "The Tourist Trap": _quest("The Tourist Trap", aliases=["tourist trap"], varp_id=197, complete_value=7, preflight_items=["Rope", "Hammer", "Spade"], stages=[_stage(0, 0, "Speak to Irena south of Shantay Pass.", "Find Ana in the desert camp.", "Irena", [3302, 3112, 0]), _stage(1, 6, "Infiltrate the camp and free Ana.", "Return to Irena.", "Irena", [3302, 3112, 0]), _stage(7, 7, "Quest complete.", None)]),
    "Fight Arena": _quest("Fight Arena", aliases=["fight arena"], varp_id=17, complete_value=6, preflight_items=["Food", "Combat gear"], combat_notes="General Khazard can be fought safely from behind the arena obstacle; bring food.", stages=[_stage(0, 0, "Speak to Lady Servil in northwest Yanille.", "Rescue her family.", "Lady Servil", [2574, 3128, 0]), _stage(1, 5, "Complete the arena fights and defeat General Khazard.", "Return to Lady Servil.", "Lady Servil", [2574, 3128, 0]), _stage(6, 6, "Quest complete.", None)]),
    "Waterfall Quest": _quest("Waterfall Quest", aliases=["waterfall"], varp_id=65, complete_value=4, preflight_items=["Rope", "Food", "Combat gear"], stages=[_stage(0, 0, "Speak to Almera at the waterfall house.", "Find Hudon and Hadley.", "Almera", [2512, 3480, 0]), _stage(1, 3, "Navigate the waterfall and retrieve the chalice.", "Return to Almera.", "Almera", [2512, 3480, 0]), _stage(4, 4, "Quest complete.", None)]),
    "Tree Gnome Village": _quest("Tree Gnome Village", aliases=["gnome village"], varp_id=111, complete_value=4, preflight_items=["Food", "Combat gear"], combat_notes="Khazard warlord can be safespotted around the village walls.", stages=[_stage(0, 0, "Speak to King Bolren in the Tree Gnome Village.", "Recover the orbs.", "King Bolren", [2542, 3169, 0]), _stage(1, 3, "Defeat Khazard commanders and recover the orbs.", "Return to King Bolren.", "King Bolren", [2542, 3169, 0]), _stage(4, 4, "Quest complete.", None)]),
    "Vampire Slayer": _quest("Vampire Slayer", aliases=["vamp slayer"], varp_id=178, complete_value=3, preflight_items=["Garlic", "Stake", "Hammer"], combat_notes="Count Draynor can be trapped behind the coffin in his room.", stages=[_stage(0, 0, "Speak to Morgan in Draynor Village.", "Get garlic and a stake.", "Morgan", [3093, 3260, 0]), _stage(1, 2, "Enter the manor and defeat Count Draynor.", "Return to Morgan.", "Count Draynor", [3077, 9774, 0]), _stage(3, 3, "Quest complete.", None)]),
    "The Knight's Sword": _quest("The Knight's Sword", aliases=["knights sword", "knight sword"], varp_id=122, complete_value=2, preflight_items=["Redberry pie", "Pickaxe"], stages=[_stage(0, 0, "Speak to the squire in the Falador courtyard.", "Find Thurgo south of Port Sarim.", "Squire", [2978, 3342, 0]), _stage(1, 1, "Obtain the blurite sword for Thurgo.", "Return to the squire.", "Squire", [2978, 3342, 0]), _stage(2, 2, "Quest complete.", None)]),
    "Witch's House": _quest("Witch's House", aliases=["witch house", "witch's house"], varp_id=226, complete_value=3, preflight_items=["Cheese", "Food", "Combat gear"], combat_notes="The Witch's experiment can be safespotted through the house doorway.", stages=[_stage(0, 0, "Speak to the boy in Taverley.", "Search the Witch's House.", "Boy", [2898, 3453, 0]), _stage(1, 2, "Defeat the experiment and retrieve the ball.", "Return the ball to the boy.", "Boy", [2898, 3453, 0]), _stage(3, 3, "Quest complete.", None)]),
    "Doric's Quest": _quest("Doric's Quest", aliases=["doric quest", "dorics quest"], varp_id=31, complete_value=1, preflight_items=["Clay", "Copper ore", "Iron ore"], stages=[_stage(0, 0, "Speak to Doric north of Falador.", "Bring Doric the requested ores.", "Doric", [2951, 3451, 0]), _stage(1, 1, "Quest complete.", None)]),
}


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value).lower()).strip()


def _match_quest(query: str) -> dict[str, Any] | None:
    needle = _norm(query)
    if not needle:
        return None
    for entry in QUEST_REGISTRY.values():
        if needle == _norm(entry["name"]) or needle in {_norm(a) for a in entry["aliases"]}:
            return entry
    candidates = [(entry, [_norm(entry["name"])] + [_norm(a) for a in entry["aliases"]]) for entry in QUEST_REGISTRY.values()]
    for entry, names in candidates:
        if any(needle in name or name in needle for name in names):
            return entry
    best = max(candidates, key=lambda pair: max(difflib.SequenceMatcher(None, needle, n).ratio() for n in pair[1]))
    score = max(difflib.SequenceMatcher(None, needle, n).ratio() for n in best[1])
    return best[0] if score >= 0.62 else None


def _source_call(source: Any, method: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
    fn = getattr(source, method, None)
    if not callable(fn):
        return {}
    raw = fn(*args, **kwargs)
    return dict(raw) if isinstance(raw, dict) else {}


def _inventory_names(raw: Any) -> dict[str, int]:
    items = raw.get("inventory", raw) if isinstance(raw, dict) else raw
    out: dict[str, int] = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        name = _norm(str(item.get("name") or ""))
        if name:
            out[name] = out.get(name, 0) + max(1, int(item.get("qty", item.get("quantity", 1)) or 1))
    return out


def resolve_quest_guide(
    quest_name: str,
    *,
    rpc_client: Any | None = None,
    live_state: dict[str, Any] | None = None,
    all_steps: bool = False,
) -> dict[str, Any]:
    """Resolve one read-only quest pointer from RPC-shaped live state."""
    state = dict(live_state or {})
    source = rpc_client
    if source is not None:
        try:
            state.setdefault("quests", _source_call(source, "quests"))
            state.setdefault("inventory", _source_call(source, "inventory"))
        except Exception:
            pass
    quests_payload = state.get("quests", {})
    if source is not None:
        try:
            quests_payload = _source_call(source, "quests") or quests_payload
        except Exception:
            pass
    quest_rows = quests_payload.get("quests", []) if isinstance(quests_payload, dict) else []
    entry = _match_quest(quest_name)
    matched_row = next((q for q in quest_rows if isinstance(q, dict) and (_norm(q.get("name", "")) == _norm(entry["name"]) if entry else _norm(q.get("name", "")) == _norm(quest_name))), None)
    base = {
        "quest": entry["name"] if entry else quest_name,
        "matched": bool(entry),
        "quest_state": matched_row.get("state") if matched_row else None,
        "stage_var": None,
        "stage_value": None,
        "current_step": None,
        "next_step": None,
        "target_npc": None,
        "target_tile": None,
        "dialogue_options": [],
        "safespot_tile": None,
        "preflight_items": [],
        "have_items": [],
        "missing_items": [],
        "combat_notes": "",
    }
    if not entry:
        base["quest_scroll_lines"] = list(quests_payload.get("quest_scroll_lines") or []) if isinstance(quests_payload, dict) else []
        return base
    base.update({
        "preflight_items": list(entry["preflight_items"]),
        "combat_notes": entry["combat_notes"],
    })
    safe_match = re.search(r"safespot_tile=(\[[^\]]+\])", entry["combat_notes"])
    if safe_match:
        try:
            import ast
            base["safespot_tile"] = ast.literal_eval(safe_match.group(1))
        except (ValueError, SyntaxError):
            pass
    var_key = "varbit_id" if entry["varbit_id"] is not None else "varp_id"
    var_id = entry[var_key]
    base["stage_var"] = {"kind": "varbit" if entry["varbit_id"] is not None else "varp", "id": var_id}
    var_payload = state.get("varbits", {})
    if source is not None:
        try:
            var_payload = _source_call(source, "varbits", [var_id]) or var_payload
        except Exception:
            pass
    values = var_payload.get("varbits", var_payload) if isinstance(var_payload, dict) else {}
    if isinstance(values, dict):
        value = values.get(str(var_id), values.get(var_id))
        if value is None and isinstance(var_payload, dict):
            value = var_payload.get("varps", {}).get(str(var_id))
        if value is not None:
            base["stage_value"] = int(value)
    if base["stage_value"] is None and matched_row:
        for key in ("varp", "varp_value", "varbit", "varbit_value", "stage_value"):
            if matched_row.get(key) is not None:
                base["stage_value"] = int(matched_row[key])
                break
    value = base["stage_value"]
    if value is not None and value == entry["complete_value"]:
        base["quest_state"] = "FINISHED"
    stage = next((s for s in entry["stages"] if value is not None and s["min_val"] <= value <= s["max_val"]), None)
    if stage is None and value is not None:
        stage = next((s for s in entry["stages"] if s["min_val"] <= value), None)
    if stage:
        base["current_step"] = stage["step"]
        base.update({k: stage[k] for k in ("next_step", "target_npc", "target_tile", "dialogue_options")})
    if all_steps:
        base["stages"] = entry["stages"]
    have = _inventory_names(state.get("inventory", {}))
    if source is not None:
        try:
            have = _inventory_names(_source_call(source, "inventory") or state.get("inventory", {}))
        except Exception:
            pass
    base["have_items"] = [item for item in entry["preflight_items"] if _norm(item) in have]
    base["missing_items"] = [item for item in entry["preflight_items"] if _norm(item) not in have]
    return base
