import io
import json
import unittest
from contextlib import redirect_stdout

from osrs_terminal.cli import main
from osrs_terminal.quest_guide import QUEST_REGISTRY, resolve_quest_guide


class FakeRpc:
    def __init__(self):
        self.calls = []

    def quests(self):
        self.calls.append("quests")
        return {
            "quests": [{"name": "Druidic Ritual", "state": "IN_PROGRESS"}],
            "quest_scroll_lines": ["Find Kaqemeex."],
        }

    def varbits(self, ids):
        self.calls.append(("varbits", ids))
        return {"varbits": {str(ids[0]): 1}}

    def inventory(self):
        self.calls.append("inventory")
        return {"inventory": [{"name": "Raw beef", "qty": 1}, {"name": "Raw chicken", "qty": 2}]}


class QuestGuideTests(unittest.TestCase):
    def test_registry_contains_roadmap_quests(self):
        required = {
            "The Grand Tree", "Druidic Ritual", "Client of Kourend",
            "Priest in Peril", "Nature Spirit", "Monkey Madness I",
            "Lost City", "Fairytale I - Growing Pains",
            "Fairytale II - Cure a Queen", "Dwarf Cannon", "Plague City",
            "Biohazard", "The Tourist Trap", "Fight Arena", "Waterfall Quest",
            "Tree Gnome Village", "Vampire Slayer", "The Knight's Sword",
            "Witch's House", "Doric's Quest",
        }
        self.assertTrue(required.issubset(QUEST_REGISTRY))

    def test_fuzzy_matching_and_varbit_stage(self):
        result = resolve_quest_guide(
            "fairy tale ii",
            live_state={"varbits": {"100": 2}, "inventory": []},
        )
        self.assertTrue(result["matched"])
        self.assertEqual(result["quest"], "Fairytale II - Cure a Queen")
        self.assertEqual(result["stage_value"], 2)
        self.assertIn("Prepare the cure", result["current_step"])

    def test_varp_stage_and_missing_items(self):
        result = resolve_quest_guide(
            "druid ritual",
            live_state={
                "quests": {"quests": [{"name": "Druidic Ritual", "state": "IN_PROGRESS"}]},
                "varbits": {"80": 0},
                "inventory": {"inventory": [{"name": "Raw beef"}, {"name": "Raw chicken"}]},
            },
        )
        self.assertEqual(result["stage_var"]["kind"], "varp")
        self.assertEqual(result["stage_value"], 0)
        self.assertEqual(result["missing_items"], ["Raw rat meat", "Raw bear meat"])
        self.assertEqual(result["have_items"], ["Raw beef", "Raw chicken"])

    def test_rpc_reads_quests_varbits_and_inventory(self):
        rpc = FakeRpc()
        result = resolve_quest_guide("druid", rpc_client=rpc)
        self.assertEqual(result["stage_value"], 1)
        self.assertIn("Raw rat meat", result["missing_items"])
        self.assertTrue(any(isinstance(call, tuple) and call[0] == "varbits" for call in rpc.calls))

    def test_unknown_quest_returns_scroll_lines(self):
        result = resolve_quest_guide(
            "A Future Quest",
            live_state={"quests": {"quest_scroll_lines": ["Do the unknown quest."]}},
        )
        self.assertFalse(result["matched"])
        self.assertEqual(result["quest_scroll_lines"], ["Do the unknown quest."])

    def test_cli_json_output(self):
        class Backend:
            def quest_guide(self, name, *, all_steps=False):
                return {"quest": name, "matched": False, "all_steps": all_steps}

            def close(self):
                pass

        output = io.StringIO()
        with redirect_stdout(output):
            code = main(["quest-guide", "--name", "Unknown", "--all-steps", "--json"], backend=Backend())
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["all_steps"], True)


if __name__ == "__main__":
    unittest.main()
