"""Data-driven Agility shortcuts used by the read-only route planner."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True)
class AgilityShortcut:
    level: int
    name: str
    object_name: str
    action: str
    start: tuple[int, int, int]
    end: tuple[int, int, int]
    seconds_saved: int
    diary_required: str | None = None

    @property
    def tiles(self) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
        return self.start, self.end

    def unlocked(self, agility_level: int, diary_flags: Iterable[str] = ()) -> bool:
        if int(agility_level) < self.level:
            return False
        if self.diary_required is None:
            return True
        return self.diary_required.lower() in {str(f).lower() for f in diary_flags}

    def to_dict(self, *, agility_level: int = 1) -> dict[str, Any]:
        return {
            "level": self.level,
            "name": self.name,
            "object_name": self.object_name,
            "action": self.action,
            "start_tile": list(self.start),
            "end_tile": list(self.end),
            "seconds_saved": self.seconds_saved,
            "diary_required": self.diary_required,
            "unlocked": self.unlocked(agility_level),
        }


SHORTCUTS: tuple[AgilityShortcut, ...] = (
    AgilityShortcut(5, "Falador Crumbling Wall", "Crumbling wall", "Climb-over", (2934, 3355, 0), (2936, 3355, 0), 18),
    AgilityShortcut(11, "Draynor–Port Sarim Crumbling Wall", "Crumbling wall", "Climb-over", (2996, 3260, 0), (2998, 3260, 0), 16),
    AgilityShortcut(21, "Varrock GE Underwall Tunnel", "Underwall tunnel", "Climb-into", (3137, 3516, 0), (3142, 3513, 0), 28),
    AgilityShortcut(26, "Falador North Underwall Tunnel", "Underwall tunnel", "Climb-into", (2948, 3310, 0), (2948, 3313, 0), 22),
    AgilityShortcut(32, "Ardougne Log Balance", "Log balance", "Walk-across", (2602, 3336, 0), (2598, 3336, 0), 20),
    AgilityShortcut(51, "Edgeville Dungeon Pipe", "Obstacle pipe", "Squeeze-through", (3149, 9906, 0), (3155, 9906, 0), 35),
    AgilityShortcut(70, "Taverley Dungeon Pipe", "Obstacle pipe", "Squeeze-through", (2886, 9799, 0), (2892, 9799, 0), 48),
    AgilityShortcut(71, "Slayer Tower Spiky Chain", "Spiky chain", "Climb-up", (3422, 3550, 1), (3422, 3550, 2), 30),
    AgilityShortcut(80, "Taverley Strange Floor", "Strange floor", "Jump-over", (2880, 9813, 0), (2878, 9813, 0), 55),
    AgilityShortcut(81, "Fremennik Slayer Crevice", "Crevice", "Squeeze-through", (2735, 10008, 0), (2730, 10008, 0), 40),
)


def unlocked_shortcuts(agility_level: int) -> list[AgilityShortcut]:
    return [shortcut for shortcut in SHORTCUTS if shortcut.unlocked(agility_level)]


def format_shortcuts(agility_level: int = 1, *, as_json: bool = False) -> str:
    records = [shortcut.to_dict(agility_level=agility_level) for shortcut in SHORTCUTS]
    if as_json:
        return json.dumps({"agility_level": int(agility_level), "shortcuts": records}, indent=2)
    lines = [f"Agility {int(agility_level)} shortcuts:"]
    for rec in records:
        state = "unlocked" if rec["unlocked"] else f"locked (requires {rec['level']})"
        lines.append(f"- {rec['name']}: {state}; {rec['action']} ({rec['seconds_saved']}s saved)")
    return "\n".join(lines)


def main_shortcuts(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="osrs-term shortcuts")
    parser.add_argument("--agility", type=int, default=1)
    parser.add_argument("--json", action="store_true")
    ns = parser.parse_args(argv)
    print(format_shortcuts(max(1, ns.agility), as_json=ns.json))
    return 0
