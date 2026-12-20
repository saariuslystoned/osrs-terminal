"""RSProx-style diff-only per-tick transcript recorder (strictly non-PII, stdlib only)."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .dialogue import normalize_dialogue

_TAG_RE = re.compile(r"<[^>]{1,40}>")
_WS_RE = re.compile(r"\s+")


def _clean_text(val: Any, *, max_len: int = 80) -> str:
    """Strip OSRS color/format tags, collapse whitespace, and bound length."""
    if val is None:
        return ""
    s = _TAG_RE.sub("", str(val))
    s = _WS_RE.sub(" ", s).strip()
    if len(s) > max_len:
        s = s[: max(1, max_len - 3)].rstrip() + "..."
    return s


def _snap_to_dict(snap: Any) -> dict[str, Any]:
    if isinstance(snap, dict):
        return snap
    to_dict = getattr(snap, "to_dict", None)
    if callable(to_dict):
        res = to_dict()
        if isinstance(res, dict):
            return res
    raise TypeError(f"Unsupported snapshot type: {type(snap).__name__}")


def _inventory_counts(inventory: list[dict[str, Any]] | None) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in inventory or []:
        if not isinstance(item, dict):
            continue
        iid = int(item.get("id", 0) or 0)
        qty = int(item.get("qty", item.get("quantity", 1)) or 0)
        if iid <= 0 or qty <= 0:
            continue
        name = _clean_text(item.get("name"), max_len=48) or f"Item#{iid}"
        counts[name] = counts.get(name, 0) + qty
    return counts


def _varbit_sig(d: dict[str, Any]) -> tuple[Any, ...]:
    return (
        d.get("ts_ms"),
        d.get("tick"),
        d.get("varbit_id"),
        d.get("varp_id"),
        d.get("old_val"),
        d.get("new_val"),
    )


def _chat_sig(c: dict[str, Any]) -> tuple[Any, ...]:
    return (
        c.get("ts_ms"),
        c.get("tick"),
        c.get("type"),
        str(c.get("text") or ""),
    )


def _selection_sig(sel: dict[str, Any] | None) -> tuple[Any, ...] | None:
    if not isinstance(sel, dict) or not sel:
        return None
    return (
        sel.get("ts_ms"),
        sel.get("tick"),
        sel.get("option"),
        sel.get("target"),
        sel.get("type"),
    )


def _ge_slot_map(ge_offers: list[dict[str, Any]] | None) -> dict[int, tuple[str, int, str, int, int, int]]:
    out: dict[int, tuple[str, int, str, int, int, int]] = {}
    for i, raw in enumerate(ge_offers or []):
        if not isinstance(raw, dict):
            continue
        slot = int(raw.get("slot", i))
        state = str(raw.get("state") or "EMPTY").strip().upper()
        iid = int(raw.get("item_id", 0) or 0)
        name = _clean_text(raw.get("item_name") or raw.get("name") or "", max_len=40)
        total_qty = int(raw.get("total_qty", 0) or 0)
        qty_sold = int(raw.get("qty_sold", 0) or 0)
        price = int(raw.get("price", 0) or 0)
        out[slot] = (state, iid, name, total_qty, qty_sold, price)
    return out


def format_diff_line(tick: int, dt_s: float, diffs: list[str]) -> str:
    """Format atomic per-tick deltas into one compact RSProx-style transcript line."""
    clean = [str(d).strip() for d in diffs if str(d).strip()]
    if not clean:
        return ""
    return f"[t{int(tick)} +{max(0.0, float(dt_s)):.1f}s] {' | '.join(clean)}"


class DiffTranscriptRecorder:
    """Stateful RSProx-style diff-only per-tick transcript recorder (strictly non-PII).

    Unchanged ticks emit 0 lines and 0 bytes.
    """

    def __init__(self, *, max_sample_lines: int = 20) -> None:
        self._max_sample_lines = max(1, int(max_sample_lines))
        self._initialized = False
        self._start_s: float = 0.0
        self._last_s: float = 0.0
        self._last_tick: int = 0
        self._last_tick_changed: bool = False

        # Previous frame state
        self._prev_tile: tuple[int, int, int] = (0, 0, 0)
        self._prev_hp: int | None = None
        self._prev_pray: int | None = None
        self._prev_run: int | None = None
        self._prev_anim: int | None = None
        self._prev_skills: dict[str, tuple[int, int]] = {}  # skill -> (level, xp)
        self._prev_inv: dict[str, int] = {}
        self._prev_dlg: tuple[bool, str, str, str, tuple[str, ...]] = (False, "none", "", "", ())
        self._prev_sel: tuple[Any, ...] | None = None
        self._prev_ge: dict[int, tuple[str, int, str, int, int, int]] = {}
        self._prev_makex_open: bool = False

        # Seen bounded ring-buffer signatures
        self._seen_varbit_sigs: set[tuple[Any, ...]] = set()
        self._seen_chat_sigs: set[tuple[Any, ...]] = set()
        self._seen_xp_sigs: set[tuple[Any, ...]] = set()

        # Accounting
        self.ticks_observed: int = 0
        self.changed_ticks: int = 0
        self.unchanged_ticks: int = 0
        self.lines_written: int = 0
        self.bytes_written: int = 0
        self.sample_lines: list[str] = []

    def _extract_skills(self, raw_skills: Any) -> dict[str, tuple[int, int]]:
        out: dict[str, tuple[int, int]] = {}
        if not isinstance(raw_skills, dict):
            return out
        for name, val in raw_skills.items():
            sname = _clean_text(name, max_len=24)
            if not sname:
                continue
            if isinstance(val, dict):
                lvl = int(val.get("level", 0) or 0)
                xp = int(val.get("xp", 0) or 0) if val.get("xp") is not None else 0
                out[sname] = (lvl, xp)
            elif isinstance(val, (int, float)):
                out[sname] = (int(val), 0)
        return out

    def _extract_dialogue_sig(self, raw_dlg: Any) -> tuple[bool, str, str, str, tuple[str, ...]]:
        dlg = normalize_dialogue(raw_dlg)
        is_open = bool(dlg.get("open", False))
        kind = str(dlg.get("kind") or "none")
        speaker = _clean_text(dlg.get("speaker"), max_len=36)
        text = _clean_text(dlg.get("text"), max_len=72)
        opts = tuple(_clean_text(o, max_len=40) for o in (dlg.get("options") or []) if _clean_text(o, max_len=40))
        return (is_open, kind, speaker, text, opts)

    def ingest(
        self,
        snapshot: Any,
        *,
        varbit_diffs: list[dict[str, Any]] | None = None,
        now_s: float | None = None,
    ) -> dict[str, Any] | None:
        """Ingest one snapshot (+ optional varbit diffs). Returns record dict iff changed, else None."""
        d = _snap_to_dict(snapshot)
        cur_s = float(time.monotonic() if now_s is None else now_s)
        tick = int(d.get("tick", 0) or 0)

        player = d.get("player") if isinstance(d.get("player"), dict) else {}
        tile = (
            int(player.get("x", 0) or 0),
            int(player.get("y", 0) or 0),
            int(player.get("plane", 0) or 0),
        )
        hp = int(player["hp"]) if player.get("hp") is not None else None
        pray = int(player["prayer"]) if player.get("prayer") is not None else None
        run = int(round(float(player["run_energy"]))) if player.get("run_energy") is not None else None
        has_anim = "animation" in player
        anim = int(player["animation"]) if (has_anim and player.get("animation") is not None) else (-1 if has_anim else None)

        skills = self._extract_skills(d.get("skills"))
        inv = _inventory_counts(d.get("inventory"))
        dlg_sig = self._extract_dialogue_sig(d.get("dialogue"))
        sel_sig = _selection_sig(d.get("last_selection"))
        ge_map = _ge_slot_map(d.get("ge_offers"))
        raw_mx = d.get("makex") if isinstance(d.get("makex"), dict) else {}
        makex_open = bool(raw_mx.get("open", False))

        all_vdiffs: list[dict[str, Any]] = []
        for vd in list(d.get("recent_varbit_diffs") or []) + list(varbit_diffs or []):
            if isinstance(vd, dict):
                all_vdiffs.append(vd)
        raw_chats = [c for c in (d.get("recent_chat") or []) if isinstance(c, dict)]
        raw_xp_drops = [x for x in (d.get("recent_xp_drops") or []) if isinstance(x, dict)]

        if not self._initialized:
            self._initialized = True
            self._start_s = cur_s
            self._last_s = cur_s
            self._last_tick = tick
            self._last_tick_changed = False
            self._prev_tile = tile
            self._prev_hp = hp
            self._prev_pray = pray
            self._prev_run = run
            self._prev_anim = anim
            self._prev_skills = skills
            self._prev_inv = inv
            self._prev_dlg = dlg_sig
            self._prev_sel = sel_sig
            self._prev_ge = ge_map
            self._prev_makex_open = makex_open
            for vd in all_vdiffs:
                self._seen_varbit_sigs.add(_varbit_sig(vd))
            for c in raw_chats:
                self._seen_chat_sigs.add(_chat_sig(c))
            for x in raw_xp_drops:
                self._seen_xp_sigs.add(
                    (x.get("ts_ms"), x.get("tick"), str(x.get("skill") or "").lower(), x.get("xp_delta"), x.get("xp_total"))
                )
            self.ticks_observed = 1
            self.unchanged_ticks = 1
            return None

        self._last_s = cur_s
        diffs: list[str] = []

        # 1. Movement
        if tile != self._prev_tile:
            x1, y1, p1 = self._prev_tile
            x2, y2, p2 = tile
            diffs.append(f"MOVE ({x1},{y1},{p1})->({x2},{y2},{p2})")
            self._prev_tile = tile

        # 2. Vitals & Animation
        if hp is not None and self._prev_hp is not None and hp != self._prev_hp:
            diffs.append(f"HP {self._prev_hp}->{hp}")
        if hp is not None:
            self._prev_hp = hp

        if pray is not None and self._prev_pray is not None and pray != self._prev_pray:
            diffs.append(f"PRAY {self._prev_pray}->{pray}")
        if pray is not None:
            self._prev_pray = pray

        if run is not None and self._prev_run is not None and run != self._prev_run:
            diffs.append(f"RUN {self._prev_run}->{run}")
        if run is not None:
            self._prev_run = run

        if has_anim and anim != self._prev_anim:
            if anim is None or anim < 0:
                if self._prev_anim is not None and self._prev_anim >= 0:
                    diffs.append("IDLE")
            else:
                diffs.append(f"ANIM {anim}")
            self._prev_anim = anim

        # 3. XP gains (prefer exact skill XP diffs, supplement with new recent_xp_drops)
        emitted_xp_skills: set[str] = set()
        for sname, (lvl, xp) in sorted(skills.items()):
            prev_lvl, prev_xp = self._prev_skills.get(sname, (lvl, xp))
            delta_xp = xp - prev_xp
            if delta_xp > 0:
                diffs.append(f"XP +{delta_xp} {sname}({lvl})")
                emitted_xp_skills.add(sname.lower())
        if skills:
            self._prev_skills = skills

        for x in raw_xp_drops:
            xsig = (x.get("ts_ms"), x.get("tick"), str(x.get("skill") or "").lower(), x.get("xp_delta"), x.get("xp_total"))
            if xsig in self._seen_xp_sigs:
                continue
            self._seen_xp_sigs.add(xsig)
            sname = _clean_text(x.get("skill"), max_len=24)
            delta = int(x.get("xp_delta", 0) or 0)
            if sname and delta > 0 and sname.lower() not in emitted_xp_skills:
                lvl = int(x.get("level") or self._prev_skills.get(sname, (0, 0))[0] or 0)
                if lvl > 0:
                    diffs.append(f"XP +{delta} {sname}({lvl})")
                else:
                    diffs.append(f"XP +{delta} {sname}")

        # 4. Inventory deltas
        all_items = sorted(set(self._prev_inv.keys()) | set(inv.keys()))
        for name in all_items:
            delta = inv.get(name, 0) - self._prev_inv.get(name, 0)
            if delta > 0:
                diffs.append(f"INV +{delta} {name}")
            elif delta < 0:
                diffs.append(f"INV {delta} {name}")
        self._prev_inv = inv

        # 5. Varbit / Varp diffs
        for vd in all_vdiffs:
            vsig = _varbit_sig(vd)
            if vsig in self._seen_varbit_sigs:
                continue
            self._seen_varbit_sigs.add(vsig)
            old_v = vd.get("old_val")
            new_v = vd.get("new_val")
            vbid = vd.get("varbit_id")
            vpid = vd.get("varp_id")
            if vbid is not None and int(vbid) >= 0:
                diffs.append(f"VARBIT {int(vbid)}: {old_v}->{new_v}")
            elif vpid is not None and int(vpid) >= 0:
                diffs.append(f"VARP {int(vpid)}: {old_v}->{new_v}")

        # 6. Dialogue
        if dlg_sig != self._prev_dlg:
            is_open, kind, speaker, text, opts = dlg_sig
            if not is_open:
                if self._prev_dlg[0]:
                    diffs.append("DIALOGUE closed")
            else:
                body = text or (", ".join(opts[:4]) if opts else "")
                if speaker and body:
                    diffs.append(f'DIALOGUE {kind} {speaker} "{body}"')
                elif speaker:
                    diffs.append(f"DIALOGUE {kind} {speaker}")
                elif body:
                    diffs.append(f'DIALOGUE {kind} "{body}"')
                else:
                    diffs.append(f"DIALOGUE {kind}")
            self._prev_dlg = dlg_sig

        # 7. Selection receipt
        if sel_sig is not None and sel_sig != self._prev_sel:
            raw_sel = d.get("last_selection") or {}
            opt = _clean_text(raw_sel.get("option"), max_len=32)
            tgt = _clean_text(raw_sel.get("target"), max_len=40)
            if opt or tgt:
                diffs.append(f"SELECT {opt} {tgt}".strip())
            self._prev_sel = sel_sig

        # 8. Chat messages (text only, no sender RSNs)
        for c in raw_chats:
            csig = _chat_sig(c)
            if csig in self._seen_chat_sigs:
                continue
            self._seen_chat_sigs.add(csig)
            msg = _clean_text(c.get("text"), max_len=80)
            if msg:
                diffs.append(f'CHAT "{msg}"')

        # 9. Grand Exchange slot transitions
        for slot in sorted(set(self._prev_ge.keys()) | set(ge_map.keys())):
            prev_entry = self._prev_ge.get(slot)
            cur_entry = ge_map.get(slot)
            if cur_entry != prev_entry:
                if cur_entry is None or cur_entry[0] == "EMPTY":
                    diffs.append(f"GE {slot} EMPTY")
                else:
                    st, iid, name, total_qty, qty_sold, price = cur_entry
                    label = name or (f"Item#{iid}" if iid > 0 else "item")
                    qty_disp = qty_sold if (st in ("BOUGHT", "SOLD") and qty_sold > 0) else total_qty
                    diffs.append(f"GE {slot} {st} {label} {qty_disp}@{price}")
        self._prev_ge = ge_map

        # 10. Make-X state transitions
        if makex_open != self._prev_makex_open:
            diffs.append("MAKEX open" if makex_open else "MAKEX closed")
            self._prev_makex_open = makex_open

        # Emit nothing on unchanged ticks (0 lines, 0 bytes)
        if not diffs:
            if tick != self._last_tick:
                self.ticks_observed += 1
                self.unchanged_ticks += 1
                self._last_tick = tick
                self._last_tick_changed = False
            return None

        dt_s = round(max(0.0, cur_s - self._start_s), 1)
        line = format_diff_line(tick, dt_s, diffs)
        self.lines_written += 1
        self.bytes_written += len((line + "\n").encode("utf-8"))
        if len(self.sample_lines) < self._max_sample_lines:
            self.sample_lines.append(line)

        if tick != self._last_tick:
            self.ticks_observed += 1
            self.changed_ticks += 1
            self._last_tick = tick
            self._last_tick_changed = True
        elif not self._last_tick_changed:
            self.changed_ticks += 1
            self.unchanged_ticks = max(0, self.unchanged_ticks - 1)
            self._last_tick_changed = True

        return {
            "t": tick,
            "dt": dt_s,
            "d": diffs,
            "line": line,
        }

    def summary(
        self,
        *,
        duration_s: float | None = None,
        out_log: str | None = None,
        out_jsonl: str | None = None,
    ) -> dict[str, Any]:
        elapsed = max(0.0, self._last_s - self._start_s) if self._initialized else 0.0
        actual_dur = float(duration_s) if duration_s is not None else elapsed
        # Avoid divide-by-zero; if synthetic tick-only test didn't advance wall-clock, infer from 0.6s/tick
        rate_dur = actual_dur if actual_dur > 0.0 else max(0.6, self.ticks_observed * 0.6)
        est_kb_hr = round((self.bytes_written / 1024.0) * (3600.0 / rate_dur), 2) if self.bytes_written > 0 else 0.0
        return {
            "schema": "osrs-terminal.transcript.v1",
            "duration_s": round(max(0.0, actual_dur), 2),
            "ticks_observed": self.ticks_observed,
            "changed_ticks": self.changed_ticks,
            "unchanged_ticks": self.unchanged_ticks,
            "lines_written": self.lines_written,
            "bytes_written": self.bytes_written,
            "estimated_kb_per_hr": est_kb_hr,
            "sample_lines": list(self.sample_lines),
            "out_log": out_log,
            "out_jsonl": out_jsonl,
        }


def record_transcript(
    backend: Any,
    *,
    duration_s: float = 30.0,
    poll_interval_ms: int = 600,
    out_log: str | None = None,
    out_jsonl: str | None = None,
) -> dict[str, Any]:
    """Record RSProx-style diff-only tick transcript for `duration_s` (or until Ctrl-C)."""
    dur = max(0.0, float(duration_s))
    poll_s = max(0.02, float(poll_interval_ms) / 1000.0)
    recorder = DiffTranscriptRecorder()
    t0 = time.monotonic()
    deadline = t0 + dur
    last_vdiff_tick = 0

    log_fp = None
    jsonl_fp = None
    try:
        if out_log:
            p_log = Path(out_log).expanduser()
            p_log.parent.mkdir(parents=True, exist_ok=True)
            log_fp = p_log.open("w", encoding="utf-8")
        if out_jsonl:
            p_jsonl = Path(out_jsonl).expanduser()
            p_jsonl.parent.mkdir(parents=True, exist_ok=True)
            jsonl_fp = p_jsonl.open("w", encoding="utf-8")

        while True:
            now = time.monotonic()
            snap = backend.snapshot(compact=True)
            vdiffs: list[dict[str, Any]] = []
            if hasattr(backend, "varbit_diffs"):
                try:
                    vd_resp = backend.varbit_diffs(since_tick=last_vdiff_tick, limit=50)
                    if isinstance(vd_resp, dict):
                        vdiffs = list(vd_resp.get("diffs") or [])
                        vd_tick = int(vd_resp.get("tick", 0) or 0)
                        if vd_tick > last_vdiff_tick:
                            last_vdiff_tick = vd_tick
                except Exception:
                    vdiffs = []

            rec = recorder.ingest(snap, varbit_diffs=vdiffs, now_s=now)
            if rec is not None:
                if log_fp is not None:
                    log_fp.write(rec["line"] + "\n")
                    log_fp.flush()
                if jsonl_fp is not None:
                    jsonl_fp.write(
                        json.dumps({"t": rec["t"], "dt": rec["dt"], "d": rec["d"]}, separators=(",", ":")) + "\n"
                    )
                    jsonl_fp.flush()

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(poll_s, remaining))
    except KeyboardInterrupt:
        pass
    finally:
        if log_fp is not None:
            log_fp.close()
        if jsonl_fp is not None:
            jsonl_fp.close()

    actual_dur = max(0.0, time.monotonic() - t0)
    return recorder.summary(duration_s=actual_dur, out_log=out_log, out_jsonl=out_jsonl)
