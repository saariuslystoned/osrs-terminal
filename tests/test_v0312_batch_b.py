"""Batch B v0.3.12 read-only telemetry tests (quests/journal, opaque dialogue/modals, recent_chat, quick-prayer, autocast)."""
import unittest
from unittest import mock

from osrs_terminal import __version__
from osrs_terminal.backend import LiveBackend
from osrs_terminal.cli import build_parser, main
from osrs_terminal.dialogue import normalize_dialogue
from osrs_terminal.rpc_client import RuneLiteRpcClient


class TestV0312Version(unittest.TestCase):
    def test_version(self):
        self.assertEqual(__version__, "0.3.12")


class TestQuests(unittest.TestCase):
    def _backend_with_rpc(self, payload):
        backend = LiveBackend(mode="rpc")
        backend._rpc = mock.Mock()
        backend._rpc.endpoint = mock.Mock()
        backend._rpc.quests.return_value = payload
        return backend

    def test_quests_state_filters_and_summary(self):
        payload = {
            "schema": "osrs-terminal.rpc.v1", "tick": 5, "logged_in": True,
            "quests": [
                {"id": 1, "name": "Cook's Assistant", "state": "FINISHED"},
                {"id": 2, "name": "Rune Mysteries", "state": "IN_PROGRESS"},
                {"id": 3, "name": "Sheep Shearer", "state": "NOT_STARTED"},
            ],
            "summary": {"total": 3, "not_started": 1, "in_progress": 1, "finished": 1},
            "quest_journal_open": True,
            "quest_scroll_lines": ["Cook's Assistant", "Talk to the Cook."],
            "quest_journal_title": "Cook's Assistant",
        }
        b = self._backend_with_rpc(payload)
        out = b.quests_state()
        self.assertEqual(out["source"], "rpc")
        self.assertEqual(len(out["quests"]), 3)
        self.assertEqual(out["summary"]["finished"], 1)
        self.assertEqual(out["quest_scroll_lines"][0], "Cook's Assistant")

    def test_quests_state_name_and_state_filters_passed(self):
        payload = {
            "schema": "x", "quests": [{"id": 2, "name": "Rune Mysteries", "state": "IN_PROGRESS"}],
            "summary": {"total": 3, "not_started": 1, "in_progress": 1, "finished": 1},
        }
        b = self._backend_with_rpc(payload)
        out = b.quests_state(name="rune", state="IN_PROGRESS")
        b._rpc.quests.assert_called_once_with(name="rune", state="IN_PROGRESS")
        self.assertEqual(out["quests"][0]["name"], "Rune Mysteries")

    def test_cli_quests_parser(self):
        parser = build_parser()
        ns = parser.parse_args(["quests", "--name", "rune", "--state", "IN_PROGRESS", "--json"])
        self.assertEqual(ns.command, "quests")
        self.assertEqual(ns.name, "rune")
        self.assertEqual(ns.state, "IN_PROGRESS")

    def test_cli_quests_main_json(self):
        b = mock.Mock()
        b.quests_state.return_value = {"quests": [], "summary": {"total": 0}}
        rc = main(["quests", "--json"], backend=b)
        self.assertEqual(rc, 0)
        b.quests_state.assert_called_once()

    def test_rpc_client_quests(self):
        c = RuneLiteRpcClient(rpc_url="http://127.0.0.1:37800", token="t")
        c._endpoint = mock.Mock()
        c._get_json = mock.Mock(return_value={"quests": []})
        out = c.quests(name="rune", state="finished")
        self.assertIn("name=rune", c._get_json.call_args.args[0])
        self.assertIn("state=FINISHED", c._get_json.call_args.args[0])
        self.assertEqual(out, {"quests": []})


class TestOpaqueDialogueAndModals(unittest.TestCase):
    def test_normalize_preserves_modal_text(self):
        d = normalize_dialogue({"open": True, "kind": "continue", "widget_group": 229,
                                 "modal_text": "Shantay Pass requires 10 coins.", "modal_lines": ["Shantay Pass requires 10 coins."]})
        self.assertEqual(d["text"], "Shantay Pass requires 10 coins.")
        self.assertEqual(d["modal_text"], "Shantay Pass requires 10 coins.")
        self.assertEqual(d["modal_lines"], ["Shantay Pass requires 10 coins."])

    def test_normalize_text_preserved_when_present(self):
        d = normalize_dialogue({"open": True, "text": "Mercenary Captain: Halt!", "widget_group": 229})
        self.assertEqual(d["text"], "Mercenary Captain: Halt!")

    def test_backend_ui_modals_defaults(self):
        b = mock.Mock()
        # mock mode fallback path via LiveBackend mock
        lb = LiveBackend(mode="mock")
        out = lb.ui_modals_state()
        self.assertIn("modal_text", out)
        self.assertIn("modal_lines", out)
        self.assertIn("quest_scroll_lines", str(out.get("quest_scroll")))


class TestRecentChatMicroReads(unittest.TestCase):
    def test_player_and_dialogue_include_recent_chat(self):
        lb = LiveBackend(mode="mock")
        lb._rpc = mock.Mock()
        # mock-mode path through snapshot: dialogue_state includes recent_chat key
        out = lb.dialogue_state()
        self.assertIn("recent_chat", out)
        self.assertIsInstance(out["recent_chat"], list)
        self.assertLessEqual(len(out["recent_chat"]), 8)

    def test_rpc_client_combat_and_quests_methods_exist(self):
        c = RuneLiteRpcClient(rpc_url="http://127.0.0.1:37800", token="t")
        c._endpoint = mock.Mock()
        c._get_json = mock.Mock(return_value={"ok": True})
        self.assertEqual(c.combat(), {"ok": True})
        c._get_json.assert_called_with("/v1/combat")


class TestQuickPrayer(unittest.TestCase):
    def test_prayer_state_defaults(self):
        lb = LiveBackend(mode="mock")
        out = lb.prayer_state()
        self.assertIn("quick_prayer_mask", out)
        self.assertIn("quick_prayers", out)
        self.assertEqual(out["quick_prayer_mask"], 0)

    def test_rpc_prayer_passthrough(self):
        lb = LiveBackend(mode="rpc")
        lb._rpc = mock.Mock()
        lb._rpc.endpoint = mock.Mock()
        lb._rpc.prayer.return_value = {"schema": "x", "quick_prayer_mask": 7, "quick_prayers": ["Thick Skin"]}
        out = lb.prayer_state()
        self.assertEqual(out["quick_prayer_mask"], 7)
        self.assertEqual(out["quick_prayers"], ["Thick Skin"])


class TestAutocast(unittest.TestCase):
    def test_combat_state_autocast_defaults(self):
        lb = LiveBackend(mode="mock")
        out = lb.combat_state()
        self.assertIn("combat", out)
        self.assertIn("autocast_spell", out["combat"])
        self.assertIn("autocast_boxes", out["combat"])

    def test_combat_state_rpc(self):
        lb = LiveBackend(mode="rpc")
        lb._rpc = mock.Mock()
        lb._rpc.endpoint = mock.Mock()
        lb._rpc.combat.return_value = {"combat": {"in_combat": True, "autocast_spell": 1422, "autocast_boxes": [[1, 2, 3, 4]]}}
        out = lb.combat_state()
        self.assertEqual(out["combat"]["autocast_spell"], 1422)

    def test_cli_combat_parser(self):
        ns = build_parser().parse_args(["combat", "--json"])
        self.assertEqual(ns.command, "combat")

    def test_npc_health_telemetry_passthrough_and_formatting(self):
        from osrs_terminal.rpc_client import rpc_snapshot_to_world
        from osrs_terminal.tui import format_combat, format_entities

        raw_snap = {
            "logged_in": True,
            "tick": 5730,
            "player": {"tile": [2511, 4634, 0], "hp": 31, "max_hp": 36, "prayer": 32, "max_prayer": 43},
            "combat": {
                "in_combat": True,
                "autocast_spell": 5,
                "autocast_boxes": [[638, 345, 72, 42]],
                "autocast_picker_spells": [{"name": "Wind Bolt", "box": [562, 245, 24, 24]}],
                "attackers": [
                    {
                        "id": 983,
                        "name": "Dagannoth mother",
                        "combat_level": 100,
                        "tile": [2514, 4634, 0],
                        "health_ratio": 9,
                        "health_scale": 30,
                        "health_pct": 30.0,
                        "is_dead": False,
                        "size": 3,
                    }
                ],
                "recent_hitsplats": [],
            },
        }
        raw_entities = {
            "npcs": [
                {
                    "id": 983,
                    "name": "Dagannoth mother",
                    "combat_level": 100,
                    "tile": [2514, 4634, 0],
                    "distance": 3,
                    "health_ratio": 9,
                    "health_scale": 30,
                    "health_pct": 30.0,
                    "is_dead": False,
                    "size": 3,
                }
            ],
            "objects": [],
            "ground_items": [],
        }
        ws = rpc_snapshot_to_world(raw_snap, raw_entities=raw_entities)
        self.assertEqual(ws.npcs[0]["health_pct"], 30.0)
        self.assertEqual(ws.npcs[0]["size"], 3)
        self.assertEqual(ws.combat["attackers"][0]["health_pct"], 30.0)
        self.assertEqual(ws.combat["autocast_picker_spells"][0]["name"], "Wind Bolt")

        ent_txt = format_entities(raw_entities, player_xy=(2511, 4634))
        self.assertIn("hp=30.0%", ent_txt)
        cbt_txt = format_combat({"combat": ws.combat})
        self.assertIn("hp=30.0%", cbt_txt)


if __name__ == "__main__":
    unittest.main()
