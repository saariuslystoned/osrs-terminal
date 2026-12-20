"""Strictly read-only fast-skip dialogue planner, F2P quest presets, and click-count cache.

Never injects input or touches credentials/PII. Computes deterministic dialogue hashes,
classifies dialogue panels (`continue`, `please_wait`, `options`, `closed`), matches
explicit or preset quest choices, and optionally tracks non-PII per-speaker continue counts.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Iterable

VALID_DIALOGUE_KINDS: frozenset[str] = frozenset({"closed", "options", "please_wait", "continue"})

# Public OSRS Wiki F2P quest dialogue choice strings
QUEST_DIALOGUE_PRESETS: dict[str, list[str]] = {
    "rune_mysteries": [
        "Have you any quests for me?",
        "Yes.",
        "I'm looking for the head wizard.",
        "Ok, here you are.",
        "Yes, certainly.",
        "I have been sent here with a package for you.",
    ],
    "restless_ghost": [
        "I'm looking for a quest!",
        "Yes.",
        "Father Aereck sent me to talk to you.",
        "He's got a ghost haunting his graveyard.",
        "Yep, now tell me what the problem is.",
    ],
    "goblin_diplomacy": [
        "Do you want me to pick an armour colour for you?",
        "What about a different colour?",
        "I have some orange armour here.",
        "I have some blue armour here.",
        "I have some brown armour here.",
    ],
    "dorics_quest": [
        "I wanted to use your anvils.",
        "Yes, I will get you the materials.",
        "Certainly, I'll be right back!",
    ],
    "cooks_assistant": [
        "What's wrong?",
        "Yes.",
        "I'm always happy to help a cook in distress.",
        "Actually, I know where to find this stuff.",
    ],
    "witchs_potion": [
        "I am in search of a quest.",
        "Yes, help me become one with my darker side.",
    ],
    "demon_slayer": [
        "Can you tell me my fortune?",
        "Okay, where is he? I'll kill him for you!",
        "So how did Wally kill Delrith?",
        "What is the magical incantation?",
        "I'm looking for Sir Prysin.",
        "Aris said I should come and talk to you.",
        "I need to find Silverlight.",
        "He's back and unfortunately I've got to deal with him.",
        "So give me the keys!",
        "Can you give me your key?",
    ],
    "pirates_treasure": [
        "I'm in search of treasure.",
        "Yes.",
        "I've got some rum for you.",
        "Can I journey on this ship?",
        "Search away, I have nothing to hide.",
        "Ok.",
    ],
}


def _norm_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def _norm_box(raw: Any) -> list[int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            if any(isinstance(v, bool) for v in raw):
                return None
            x, y, w, h = int(raw[0]), int(raw[1]), int(raw[2]), int(raw[3])
            if w <= 0 or h <= 0:
                return None
            return [x, y, w, h]
        except (TypeError, ValueError):
            return None
    return None


def compute_dialogue_hash(
    *,
    kind: str,
    widget_group: int | None,
    speaker: str | None,
    text: str | None,
    options: list[str],
) -> str:
    """Compute a deterministic 12-char hex SHA-256 over canonical dialogue fields."""
    wg = "" if widget_group is None else str(widget_group)
    sp = speaker or ""
    tx = text or ""
    opts = "|".join(options)
    raw = f"{kind}|{wg}|{sp}|{tx}|{opts}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def normalize_dialogue(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize a dialogue payload (v0.2.3 RPC or legacy pre-v0.2.3/live-trace fallback)."""
    d = raw if isinstance(raw, dict) else {}
    is_open = bool(d.get("open", False))
    speaker = str(d["speaker"]) if d.get("speaker") is not None else None
    # Preserve opaque modal/dialogue text (229/217/219/231) when present.
    modal_text_raw = d.get("modal_text") or d.get("text")
    text = str(d["text"]) if d.get("text") is not None else None
    if text is None and modal_text_raw is not None and str(modal_text_raw).strip():
        text = str(modal_text_raw)
    if (text is None or not str(text).strip()) and d.get("modal_lines"):
        _ml = [str(x) for x in d["modal_lines"] if x and str(x).strip()]
        if _ml:
            text = " ".join(_ml)
    if (text is None or not str(text).strip()) and d.get("dialogue_lines"):
        _dl = [str(x) for x in d["dialogue_lines"] if x and str(x).strip()]
        if _dl:
            text = " ".join(_dl)
    if text is not None and not str(text).strip():
        text = None
    modal_text = str(d["modal_text"]) if d.get("modal_text") is not None else (text or "")
    modal_lines = [str(x) for x in (d.get("modal_lines") or []) if x and str(x).strip()]
    dialogue_lines = [str(x) for x in (d.get("dialogue_lines") or []) if x and str(x).strip()]
    if dialogue_lines and not modal_lines:
        modal_lines = list(dialogue_lines)
    options = [str(o) for o in (d.get("options") or []) if o is not None]

    # Option items (preserve explicit items + has_hotkeys + key=None; only synthesize 1..N for legacy hotkey payloads)
    raw_items = d.get("option_items")
    raw_has_hotkeys = d.get("has_hotkeys")
    any_null_key = isinstance(raw_items, list) and any(
        isinstance(item, dict) and ("key" in item) and (item["key"] is None)
        for item in raw_items
    )
    if raw_has_hotkeys is False or any_null_key:
        has_hotkeys = False
    else:
        has_hotkeys = True

    option_items: list[dict[str, Any]] = []
    if isinstance(raw_items, list) and raw_items:
        for i, item in enumerate(raw_items, start=1):
            if not isinstance(item, dict):
                continue
            item_text = str(item.get("text") or "")
            item_idx = int(item.get("index", i) or i)
            raw_k = item.get("key")
            if not has_hotkeys or ("key" in item and raw_k is None):
                item_key: str | None = None
            elif raw_k is not None and str(raw_k).strip():
                item_key = str(raw_k).strip()
            else:
                item_key = str(item_idx)
            option_items.append(
                {
                    "key": item_key,
                    "index": item_idx,
                    "text": item_text,
                    "box": _norm_box(item.get("box")),
                }
            )
        if not options and option_items:
            options = [it["text"] for it in option_items]
    elif options:
        for i, opt in enumerate(options, start=1):
            option_items.append({"key": None if not has_hotkeys else str(i), "index": i, "text": opt, "box": None})

    is_please_wait = bool(d.get("is_please_wait", False))
    raw_kind = str(d.get("kind") or "").strip().lower()
    if not is_open:
        kind = "closed"
        is_please_wait = False
    elif raw_kind in VALID_DIALOGUE_KINDS and raw_kind != "closed":
        kind = raw_kind
        if kind == "please_wait":
            is_please_wait = True
    elif is_please_wait:
        kind = "please_wait"
    elif option_items:
        kind = "options"
    else:
        kind = "continue"

    wg_raw = d.get("widget_group")
    widget_group = int(wg_raw) if wg_raw is not None else None
    continue_box = _norm_box(d.get("continue_box"))

    if not is_open or kind == "closed":
        dialogue_hash: str | None = None
    else:
        raw_hash = d.get("dialogue_hash")
        if isinstance(raw_hash, str) and raw_hash.strip():
            dialogue_hash = raw_hash.strip()
        else:
            dialogue_hash = compute_dialogue_hash(
                kind=kind,
                widget_group=widget_group,
                speaker=speaker,
                text=text,
                options=options,
            )

    return {
        "open": is_open,
        "speaker": speaker,
        "text": text,
        "modal_text": modal_text,
        "modal_lines": modal_lines,
        "dialogue_lines": dialogue_lines,
        "options": options,
        "kind": kind,
        "widget_group": widget_group,
        "is_please_wait": is_please_wait,
        "has_hotkeys": has_hotkeys,
        "continue_box": continue_box,
        "option_items": option_items,
        "dialogue_hash": dialogue_hash,
    }


def resolve_preset_choices(preset: str | None) -> list[str]:
    """Return ordered choice strings for a named F2P quest preset (empty if unknown)."""
    if not preset or not preset.strip():
        return []
    key = _norm_key(preset)
    if key in QUEST_DIALOGUE_PRESETS:
        return list(QUEST_DIALOGUE_PRESETS[key])
    # Allow compact alias without underscores (e.g. "runemysteries")
    compact = key.replace("_", "")
    for pname, pchoices in QUEST_DIALOGUE_PRESETS.items():
        if pname.replace("_", "") == compact:
            return list(pchoices)
    return []


def plan_dialogue_step(
    dialogue: dict[str, Any],
    *,
    choices: list[str] | None = None,
    preset: str | None = None,
    prediction: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Plan the next strictly read-only dialogue action without injecting input."""
    dlg = normalize_dialogue(dialogue)
    kind = dlg["kind"]

    if kind == "closed":
        return {
            "status": "done",
            "action": "none",
            "key": None,
            "click_box": None,
            "dialogue": dlg,
        }

    if kind == "please_wait":
        return {
            "status": "wait",
            "action": "wait_tick",
            "key": None,
            "click_box": None,
            "recommended_wait": ["dialogue_advance"],
            "dialogue": dlg,
        }

    if kind == "continue":
        return {
            "status": "advance",
            "action": "press_space",
            "key": "Space",
            "click_box": dlg.get("continue_box"),
            "recommended_wait": ["dialogue_advance"],
            "prediction": prediction,
            "dialogue": dlg,
        }

    # kind == "options"
    option_items = dlg.get("option_items") or []
    has_hotkeys = bool(dlg.get("has_hotkeys", True))
    ordered_candidates: list[str] = []
    for raw_c in choices or []:
        s = str(raw_c).strip()
        if s:
            ordered_candidates.append(s)
    for preset_c in resolve_preset_choices(preset):
        if preset_c not in ordered_candidates:
            ordered_candidates.append(preset_c)

    if not has_hotkeys or any(item.get("key") is None for item in option_items):
        for cand in ordered_candidates:
            cand_norm = cand.strip().lower()
            exact_matches = [
                item
                for item in option_items
                if str(item.get("text") or "").strip().lower() == cand_norm
            ]
            if len(exact_matches) == 1:
                matched = exact_matches[0]
                click_box = _norm_box(matched.get("box"))
                if click_box is not None:
                    return {
                        "status": "choose",
                        "action": "click_box",
                        "key": None,
                        "matched_option": str(matched.get("text") or ""),
                        "click_box": click_box,
                        "recommended_wait": ["dialogue_advance"],
                        "dialogue": dlg,
                    }
                return {
                    "status": "need_choice",
                    "action": "ask_llm",
                    "key": None,
                    "click_box": None,
                    "options": option_items,
                    "dialogue": dlg,
                }
            if len(exact_matches) >= 2:
                return {
                    "status": "need_choice",
                    "action": "ask_llm",
                    "key": None,
                    "click_box": None,
                    "options": option_items,
                    "dialogue": dlg,
                }
        return {
            "status": "need_choice",
            "action": "ask_llm",
            "key": None,
            "click_box": None,
            "options": option_items,
            "dialogue": dlg,
        }

    for cand in ordered_candidates:
        cand_low = cand.lower()
        # 1. Exact numeric key match ("1".."5")
        for item in option_items:
            if item.get("key") is not None and str(item.get("key")).strip() == cand:
                return {
                    "status": "choose",
                    "action": "press_key",
                    "key": str(item["key"]),
                    "matched_option": str(item.get("text") or ""),
                    "click_box": item.get("box"),
                    "recommended_wait": ["dialogue_advance"],
                    "dialogue": dlg,
                }
        # 2. Case-insensitive substring match against option text
        for item in option_items:
            item_text = str(item.get("text") or "")
            if cand_low in item_text.lower():
                return {
                    "status": "choose",
                    "action": "press_key",
                    "key": str(item["key"]),
                    "matched_option": item_text,
                    "click_box": item.get("box"),
                    "recommended_wait": ["dialogue_advance"],
                    "dialogue": dlg,
                }

    return {
        "status": "need_choice",
        "action": "ask_llm",
        "key": None,
        "click_box": None,
        "options": option_items,
        "dialogue": dlg,
    }


class DialogueCacheCorruptError(ValueError):
    """On-disk dialogue cache is unusable and must not be replaced."""


def _finite_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return number


def _finite_int(value: Any, default: int = 0) -> int:
    return int(_finite_float(value, float(default)))


class DialogueCache:
    """Lightweight non-PII JSON cache tracking dialogue continue counts per (speaker, context)."""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is None:
            self.path = Path.home() / ".cache" / "osrs-terminal" / "dialogue-cache.json"
        else:
            self.path = Path(path).expanduser()

    @staticmethod
    def _entry_key(speaker: str, context_key: str) -> str:
        sp = _norm_key(speaker) or "unknown"
        ctx = _norm_key(context_key) or "default"
        return f"{sp}::{ctx}"

    def _load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"schema": "osrs-terminal.dialogue-cache.v1", "entries": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise DialogueCacheCorruptError(
                f"dialogue cache is corrupt and will not be replaced: {self.path}"
            ) from exc
        if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
            raise DialogueCacheCorruptError(
                f"dialogue cache is corrupt and will not be replaced: {self.path}"
            )
        return data

    def _save_atomic(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".dialogue-cache-", suffix=".tmp", dir=str(self.path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, sort_keys=True)
                fh.write("\n")
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, self.path)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def record(
        self,
        speaker: str,
        context_key: str,
        continue_count: int,
        options_seen: Iterable[str] = (),
        duration_s: float = 0.0,
    ) -> dict[str, Any]:
        """Record one completed dialogue run atomically (file mode 0600)."""
        data = self._load()
        entries = data["entries"]
        key = self._entry_key(speaker, context_key)
        prev = entries.get(key) if isinstance(entries.get(key), dict) else {}

        prev_runs = max(0, _finite_int(prev.get("runs", 0)))
        new_runs = prev_runs + 1
        c_cnt = max(0, _finite_int(continue_count))
        dur = max(0.0, _finite_float(duration_s))

        prev_avg_c = _finite_float(prev.get("avg_continues", 0.0))
        avg_continues = round(((prev_avg_c * prev_runs) + c_cnt) / new_runs, 2)

        prev_avg_d = _finite_float(prev.get("avg_duration_s", 0.0))
        avg_duration_s = round(((prev_avg_d * prev_runs) + dur) / new_runs, 2)

        merged_opts: list[str] = [str(o) for o in (prev.get("options_seen") or []) if o]
        for opt in options_seen:
            opt_s = str(opt).strip()
            if opt_s and opt_s not in merged_opts:
                merged_opts.append(opt_s)

        entry = {
            "speaker": _norm_key(speaker) or "unknown",
            "context_key": _norm_key(context_key) or "default",
            "runs": new_runs,
            "last_continues": c_cnt,
            "avg_continues": avg_continues,
            "options_seen": merged_opts[:32],
            "avg_duration_s": avg_duration_s,
        }
        entries[key] = entry
        self._save_atomic(data)
        return dict(entry)

    def predict(self, speaker: str, context_key: str) -> dict[str, Any]:
        """Predict expected continue presses and seen options for (speaker, context_key)."""
        data = self._load()
        key = self._entry_key(speaker, context_key)
        entry = data["entries"].get(key)
        runs = _finite_int(entry.get("runs", 0)) if isinstance(entry, dict) else 0
        if not isinstance(entry, dict) or runs <= 0:
            return {
                "known": False,
                "expected_continues": None,
                "runs": 0,
                "options_seen": [],
            }
        return {
            "known": True,
            "expected_continues": int(round(_finite_float(entry.get("avg_continues", 0.0)))),
            "runs": runs,
            "options_seen": [str(opt) for opt in (entry.get("options_seen") or []) if opt],
        }
