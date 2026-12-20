"""Strictly read-only deterministic step planners for GE, Bank, and Make-X (v0.3.1).

Never injects input, never spends GP, never mutates game state. Returns exact widget
hitboxes, keyboard shortcuts, and SSE wait predicates so an external player harness
can drive banking, Make-X skilling, and GE offers with zero screenshot polling.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

GE_BUY_LIMIT_WINDOW_S: float = 4.0 * 3600.0  # 4 hours rolling OSRS GE buy limit window


class GeLedgerCorruptError(ValueError):
    """On-disk GE buy-limit ledger is unusable and must not be replaced."""

# Common OSRS 4-hour GE buy limits for high-frequency supplies/skilling items
KNOWN_GE_BUY_LIMITS: dict[str, int] = {
    "teleport to house": 10_000,
    "varrock teleport": 10_000,
    "lumbridge teleport": 10_000,
    "falador teleport": 10_000,
    "camelot teleport": 10_000,
    "ardougne teleport": 10_000,
    "nature rune": 18_000,
    "law rune": 18_000,
    "air rune": 50_000,
    "water rune": 50_000,
    "earth rune": 50_000,
    "fire rune": 50_000,
    "dust rune": 25_000,
    "mind rune": 25_000,
    "chaos rune": 18_000,
    "death rune": 18_000,
    "blood rune": 25_000,
    "dragon bones": 7_500,
    "shark": 13_000,
    "monkfish": 13_000,
    "cooked karambwan": 13_000,
    "prayer potion(4)": 2_000,
    "stamina potion(4)": 2_000,
    "super restore(4)": 2_000,
    "amulet of glory(6)": 10_000,
    "ring of dueling(8)": 10_000,
    "games necklace(8)": 10_000,
    "ring of wealth(5)": 10_000,
    "oak logs": 18_000,
    "willow logs": 18_000,
    "teak logs": 18_000,
    "yew logs": 18_000,
    "ultracompost": 600,
    "barley seed": 600,
    "ranarr seed": 200,
    "toadflax seed": 200,
    "ranarr weed": 11_000,
    "vial of water": 13_000,
    "cannonball": 11_000,
    "feather": 30_000,
    "pure essence": 30_000,
}


def suggest_ge_reprice_bump(
    attempts: int = 0,
    *,
    age_s: float = 0.0,
    base_bump_pct: int = 5,
    max_bump_pct: int = 15,
) -> int:
    """Escalate GE instant-fill price bump (+5% -> +10% -> +15%) on slow/unfilled offers."""
    base = max(1, int(base_bump_pct))
    cap = max(base, int(max_bump_pct))
    att = max(0, int(attempts))
    age = max(0.0, float(age_s))
    tier = att
    if age >= 90.0:
        tier = max(tier, 2)
    elif age >= 30.0:
        tier = max(tier, 1)
    return min(cap, base * (tier + 1))


class GeBuyLimitTracker:
    """Rolling 4-hour OSRS GE buy-limit tracker (in-memory or optional 0600 JSON cache)."""

    def __init__(self, cache_path: str | Path | None = None) -> None:
        self._path = Path(cache_path).expanduser() if cache_path else None
        self._ledger: dict[str, list[list[float]]] = {}  # item_key -> [[ts_s, qty], ...]
        if self._path is not None and self._path.is_file():
            self._load()

    @staticmethod
    def _key(item: str | int) -> str:
        return str(item).strip().lower()

    @staticmethod
    def _ledger_row(row: Any) -> list[float] | None:
        if isinstance(row, bool) or not isinstance(row, (list, tuple)) or len(row) < 2:
            return None
        if isinstance(row[0], bool) or isinstance(row[1], bool):
            return None
        try:
            ts = float(row[0])
            qty = float(row[1])
        except (TypeError, ValueError):
            return None
        if not math.isfinite(ts) or not math.isfinite(qty):
            return None
        return [ts, qty]

    def _read_disk_ledger(self) -> dict[str, list[list[float]]]:
        if self._path is None or not self._path.is_file():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise GeLedgerCorruptError(
                f"GE buy-limit ledger is corrupt and will not be replaced: {self._path}"
            ) from exc
        if not isinstance(raw, dict):
            raise GeLedgerCorruptError(
                f"GE buy-limit ledger is corrupt and will not be replaced: {self._path}"
            )
        out: dict[str, list[list[float]]] = {}
        for key, value in raw.items():
            if not isinstance(value, list):
                raise GeLedgerCorruptError(
                    f"GE buy-limit ledger is corrupt and will not be replaced: {self._path}"
                )
            out[str(key)] = [parsed for row in value if (parsed := self._ledger_row(row)) is not None]
        return out

    def _load(self) -> None:
        self._ledger = self._read_disk_ledger()

    def _save_atomic(self, ledger: dict[str, list[list[float]]]) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(ledger, separators=(",", ":")).encode("utf-8")
        fd, tmp_name = tempfile.mkstemp(prefix=".ge-limits-", suffix=".tmp", dir=str(self._path.parent))
        try:
            os.fchmod(fd, 0o600)
            try:
                os.write(fd, data)
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp_name, self._path)
            os.chmod(self._path, 0o600)
        except OSError:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass

    def _prune(self, key: str, now_s: float) -> list[list[float]]:
        cutoff = now_s - GE_BUY_LIMIT_WINDOW_S
        rows = [r for r in self._ledger.get(key, []) if float(r[0]) > cutoff and float(r[1]) > 0]
        self._ledger[key] = rows
        return rows

    def record_purchase(self, item: str | int, qty: int, *, now_s: float | None = None) -> dict[str, Any]:
        ts = float(time.time() if now_s is None else now_s)
        q = max(0, int(qty))
        key = self._key(item)
        if self._path is not None and q > 0:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                lock_path = self._path.with_name(f"{self._path.name}.lock")
                lock_fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o600)
                try:
                    if fcntl is not None:
                        fcntl.flock(lock_fd, fcntl.LOCK_EX)
                    disk_ledger = self._read_disk_ledger()
                    cutoff = ts - GE_BUY_LIMIT_WINDOW_S
                    merged_rows = [
                        r for r in disk_ledger.get(key, []) if float(r[0]) > cutoff and float(r[1]) > 0
                    ]
                    merged_rows.append([ts, float(q)])
                    disk_ledger[key] = merged_rows
                    self._save_atomic(disk_ledger)
                    self._ledger = disk_ledger
                finally:
                    if fcntl is not None:
                        try:
                            fcntl.flock(lock_fd, fcntl.LOCK_UN)
                        except OSError:
                            pass
                    os.close(lock_fd)
            except OSError:
                rows = self._prune(key, ts)
                rows.append([ts, float(q)])
        else:
            rows = self._prune(key, ts)
            if q > 0:
                rows.append([ts, float(q)])
        return self.remaining_limit(item, now_s=ts)

    def bought_in_window(self, item: str | int, *, now_s: float | None = None) -> int:
        ts = float(time.time() if now_s is None else now_s)
        if self._path is not None and self._path.is_file():
            self._load()
        rows = self._prune(self._key(item), ts)
        return int(sum(float(r[1]) for r in rows))

    def remaining_limit(
        self,
        item: str | int,
        *,
        limit: int | None = None,
        now_s: float | None = None,
    ) -> dict[str, Any]:
        ts = float(time.time() if now_s is None else now_s)
        if self._path is not None and self._path.is_file():
            self._load()
        key = self._key(item)
        rows = self._prune(key, ts)
        bought = int(sum(float(r[1]) for r in rows))
        known_lim = int(limit) if limit is not None else KNOWN_GE_BUY_LIMITS.get(key)
        remaining = max(0, known_lim - bought) if known_lim is not None else None
        capped = bool(known_lim is not None and bought >= known_lim)
        oldest_ts = min((float(r[0]) for r in rows), default=None)
        reset_in_s = int(max(0.0, (oldest_ts + GE_BUY_LIMIT_WINDOW_S) - ts)) if oldest_ts is not None else 0
        return {
            "item": str(item),
            "bought_4h": bought,
            "limit_4h": known_lim,
            "remaining_4h": remaining,
            "capped": capped,
            "reset_in_s": reset_in_s,
        }

VALID_GE_ACTIONS: frozenset[str] = frozenset({"buy", "sell", "collect", "abort", "status"})
VALID_BANK_ACTIONS: frozenset[str] = frozenset({"deposit", "deposit_all", "deposit_gear", "withdraw", "close"})

_GE_READY_STATES: frozenset[str] = frozenset({"BOUGHT", "SOLD", "CANCELLED_BUY", "CANCELLED_SELL"})
_GE_ACTIVE_STATES: frozenset[str] = frozenset({"BUYING", "SELLING"})


def _norm_box(raw: Any) -> list[int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            return [int(raw[0]), int(raw[1]), int(raw[2]), int(raw[3])]
        except (TypeError, ValueError):
            return None
    return None


def _find_control_box(controls: list[dict[str, Any]], needles: tuple[str, ...]) -> list[int] | None:
    for needle in needles:
        nlow = needle.lower()
        for ctrl in controls:
            if not isinstance(ctrl, dict):
                continue
            label = str(ctrl.get("label") or "").strip().lower()
            action = str(ctrl.get("action") or "").strip().lower()
            if label == nlow or action == nlow or nlow in label or nlow in action:
                box = _norm_box(ctrl.get("box"))
                if box is not None:
                    return box
    return None


def _item_matches_selected(
    expected_item: str,
    selected_item_id: int | None,
    selected_item_name: str | None,
) -> bool:
    want = expected_item.strip().lower()
    if not want:
        return True
    if want.isdigit() and selected_item_id is not None and int(selected_item_id) == int(want):
        return True
    sel = (selected_item_name or "").strip().lower()
    if not sel:
        return False
    if sel == want:
        return True
    # Allow prefix match for charged variants like "Amulet of glory" -> "Amulet of glory(6)"
    if sel.startswith(want + "(") or sel.startswith(want + " ("):
        return True
    return False


def plan_ge_step(
    ge_state: dict[str, Any],
    *,
    action: str,
    item: str | None = None,
    qty: int = 1,
    price: int | None = None,
    slot: int | None = None,
    bump_pct: int = 5,
    to_bank: bool = True,
) -> dict[str, Any]:
    """Plan the next strictly read-only Grand Exchange step across closed/overview/search/offer_setup/offer_status."""
    act = str(action).strip().lower()
    if act not in VALID_GE_ACTIONS:
        raise ValueError(f"Unsupported GE action {action!r}; expected one of {sorted(VALID_GE_ACTIONS)}")

    is_open = bool(ge_state.get("open", False))
    mode = str(ge_state.get("mode") or ("overview" if is_open else "closed")).strip().lower()
    slots = [s for s in (ge_state.get("slots") or []) if isinstance(s, dict)]
    setup = ge_state.get("setup") if isinstance(ge_state.get("setup"), dict) else {}
    search_results = [r for r in (ge_state.get("search_results") or []) if isinstance(r, dict)]
    input_prompt = ge_state.get("input_prompt") if isinstance(ge_state.get("input_prompt"), dict) else {}
    collect_to_bank_box = _norm_box(ge_state.get("collect_to_bank_box"))
    collect_to_inv_box = _norm_box(ge_state.get("collect_to_inv_box"))
    collect_box = _norm_box(ge_state.get("collect_box"))
    coins = int(ge_state.get("inventory_coins", 0) or 0)

    empty_slots = [s for s in slots if str(s.get("state") or "EMPTY").upper() == "EMPTY"]
    active_slots = [s for s in slots if str(s.get("state") or "").upper() in _GE_ACTIVE_STATES]
    ready_slots = [s for s in slots if str(s.get("state") or "").upper() in _GE_READY_STATES]

    if act == "status":
        return {
            "status": "status",
            "action": "status",
            "open": is_open,
            "mode": mode,
            "inventory_coins": coins,
            "active_slots": [
                {
                    "slot": s.get("slot"),
                    "state": s.get("state"),
                    "item_name": s.get("item_name"),
                    "qty_sold": s.get("qty_sold", 0),
                    "total_qty": s.get("total_qty", 0),
                    "price": s.get("price", 0),
                }
                for s in active_slots
            ],
            "ready_slots": [
                {
                    "slot": s.get("slot"),
                    "state": s.get("state"),
                    "item_name": s.get("item_name"),
                    "qty_sold": s.get("qty_sold", 0),
                    "total_qty": s.get("total_qty", 0),
                }
                for s in ready_slots
            ],
            "empty_slot_indices": [int(s.get("slot", 0)) for s in empty_slots],
        }

    if not is_open or mode == "closed":
        return {
            "status": "open_ge",
            "action": act,
            "mode": "closed",
            "click_box": None,
            "recommended_wait": ["ge_open"],
        }

    if act == "collect":
        preferred_collect = (
            (collect_to_bank_box or collect_to_inv_box or collect_box)
            if to_bank
            else (collect_to_inv_box or collect_box or collect_to_bank_box)
        )
        # If outside overview (e.g. offer_setup / search) and no collect button is visible, click Back first!
        if mode != "overview" and preferred_collect is None:
            return {
                "status": "click_back",
                "action": "collect",
                "mode": mode,
                "to_bank": bool(to_bank),
                "click_box": _norm_box(setup.get("back_box")),
                "ready_slots": [int(s.get("slot", 0)) for s in ready_slots],
                "recommended_wait": ["tick=+1"],
            }
        collect_target = "bank" if (to_bank and collect_to_bank_box is not None) else ("inventory" if collect_to_inv_box is not None else "default")
        return {
            "status": "collect",
            "action": "collect",
            "to_bank": bool(to_bank),
            "collect_target": collect_target,
            "click_box": preferred_collect,
            "ready_slots": [int(s.get("slot", 0)) for s in ready_slots],
            "recommended_wait": ["tick=+2"] if collect_target == "bank" else ["inv_delta", "tick=+2"],
        }

    if act == "abort":
        target_slot: dict[str, Any] | None = None
        if slot is not None:
            for s in active_slots:
                if int(s.get("slot", -1)) == int(slot):
                    target_slot = s
                    break
        if target_slot is None and item and item.strip():
            item_low = item.strip().lower()
            for s in active_slots:
                if item_low in str(s.get("item_name") or "").lower():
                    target_slot = s
                    break
        if target_slot is None and active_slots:
            target_slot = active_slots[0]
        if target_slot is None:
            return {
                "status": "no_active_slot",
                "action": "abort",
                "click_box": None,
                "recommended_wait": [],
            }
        return {
            "status": "abort_slot",
            "action": "abort",
            "slot": int(target_slot.get("slot", 0)),
            "item_name": target_slot.get("item_name"),
            "state": target_slot.get("state"),
            "click_box": target_slot.get("slot_box"),
            "recommended_wait": ["tick=+2"],
        }

    # act in {"buy", "sell"}
    if mode == "overview":
        chosen: dict[str, Any] | None = None
        if slot is not None:
            for s in slots:
                if int(s.get("slot", -1)) == int(slot):
                    chosen = s
                    break
        if chosen is None and empty_slots:
            chosen = empty_slots[0]
        if chosen is None:
            return {
                "status": "no_empty_slot",
                "action": act,
                "ready_slots": [int(s.get("slot", 0)) for s in ready_slots],
                "click_box": (collect_to_bank_box or collect_to_inv_box or collect_box) if to_bank else (collect_to_inv_box or collect_box),
                "recommended_wait": ["ge_filled"],
            }
        click_box = chosen.get("buy_box") if act == "buy" else chosen.get("sell_box")
        if click_box is None:
            click_box = chosen.get("slot_box")
        return {
            "status": "open_slot",
            "action": act,
            "slot": int(chosen.get("slot", 0)),
            "click_box": click_box,
            "recommended_wait": ["tick=+1"],
        }

    if mode == "search":
        query = (item or "").strip()
        current_query = str(input_prompt.get("value") or "")
        if query:
            q_low = query.lower()
            exact_hit = next((r for r in search_results if str(r.get("name") or "").strip().lower() == q_low), None)
            sub_hit = next((r for r in search_results if q_low in str(r.get("name") or "").lower()), None)
            hit = exact_hit or sub_hit
            if hit is not None:
                return {
                    "status": "select_search_result",
                    "action": act,
                    "item": hit.get("name"),
                    "item_id": hit.get("item_id"),
                    "click_box": _norm_box(hit.get("box")),
                    "recommended_wait": ["tick=+1"],
                }
        needs_clear = bool(current_query) and bool(query) and not query.lower().startswith(current_query.lower())
        return {
            "status": "type_search",
            "action": act,
            "text": query,
            "current_query": current_query,
            "needs_clear": needs_clear,
            "click_box": None,
            "recommended_wait": ["tick=+1"],
        }

    if mode == "offer_setup":
        controls = [c for c in (setup.get("controls") or []) if isinstance(c, dict)]
        want_qty = max(1, int(qty))

        # Parse v0.3.5 staged-draft telemetry (falling back gracefully on pre-v0.3.5 payloads)
        has_sel_id = "selected_item_id" in setup
        selected_item_id = int(setup["selected_item_id"]) if (has_sel_id and setup["selected_item_id"] is not None) else None
        selected_item_name = str(setup["selected_item_name"]) if setup.get("selected_item_name") else None
        raw_qty = setup.get("offer_qty") if setup.get("offer_qty") is not None else setup.get("current_qty")
        offer_qty = int(raw_qty) if raw_qty is not None else None
        raw_price = setup.get("offer_price") if setup.get("offer_price") is not None else setup.get("current_price")
        offer_price = int(raw_price) if raw_price is not None else None
        guide_price = int(setup.get("guide_price", 0) or 0)
        total_cost = int(setup.get("total_cost", 0) or 0)
        if total_cost <= 0 and offer_qty and offer_qty > 0 and offer_price and offer_price > 0:
            total_cost = offer_qty * offer_price

        draft_fields_present = any(
            k in setup for k in ("selected_item_id", "offer_qty", "offer_price", "current_qty", "current_price")
        )

        # If chatbox numeric input prompt is already open, type quantity/price OR press Enter retry if already typed!
        if bool(input_prompt.get("open", False)):
            title_low = str(input_prompt.get("title") or "").lower()
            cur_val = str(input_prompt.get("value") or "").strip().replace(",", "")
            if "price" in title_low:
                target_p = (
                    max(1, int(price))
                    if price is not None
                    else (
                        max(1, round(guide_price * (1.0 + (int(bump_pct) if act == "buy" else -int(bump_pct)) / 100.0)))
                        if guide_price > 0
                        else 0
                    )
                )
                target_str = str(target_p) if target_p > 0 else ""
                if target_str and cur_val == target_str:
                    return {
                        "status": "press_enter_retry",
                        "action": act,
                        "field": "price",
                        "already_typed": True,
                        "text": "",
                        "key": "Enter",
                        "click_box": None,
                        "recommended_wait": ["tick=+1"],
                    }
                return {
                    "status": "type_price",
                    "action": act,
                    "text": target_str,
                    "key": "Enter",
                    "click_box": None,
                    "recommended_wait": ["tick=+1"],
                }
            qty_str = str(want_qty)
            if cur_val == qty_str:
                return {
                    "status": "press_enter_retry",
                    "action": act,
                    "field": "quantity",
                    "already_typed": True,
                    "text": "",
                    "key": "Enter",
                    "click_box": None,
                    "recommended_wait": ["tick=+1"],
                }
            return {
                "status": "type_quantity",
                "action": act,
                "text": qty_str,
                "key": "Enter",
                "click_box": None,
                "recommended_wait": ["tick=+1"],
            }

        # Step -1: Verify offer side (buy vs sell) and requested slot if explicitly provided
        has_offer_type = "offer_type" in setup and setup.get("offer_type") is not None
        observed_side = str(setup.get("offer_type") or "unknown").strip().lower()
        back_box = _norm_box(setup.get("back_box")) or _find_control_box(controls, ("back",))
        if observed_side in ("buy", "sell") and observed_side != act:
            return {
                "status": "click_back",
                "action": act,
                "reason": f"offer_type_mismatch: observed={observed_side}, expected={act}",
                "observed_offer_type": observed_side,
                "click_box": back_box,
                "recommended_wait": ["tick=+1"],
            }
        if slot is not None and "selected_slot" in setup and setup.get("selected_slot") is not None:
            if int(setup["selected_slot"]) != int(slot):
                return {
                    "status": "click_back",
                    "action": act,
                    "reason": f"slot_mismatch: observed={setup['selected_slot']}, expected={slot}",
                    "click_box": back_box,
                    "recommended_wait": ["tick=+1"],
                }

        # Step 0: Verify item selection when v0.3.5 draft telemetry is present
        if has_sel_id:
            no_item = selected_item_id is None or selected_item_id <= 0
            wrong_item = (not no_item) and bool(item and item.strip()) and not _item_matches_selected(
                str(item), selected_item_id, selected_item_name
            )
            if no_item or wrong_item:
                choose_box = _norm_box(setup.get("choose_item_box")) or _find_control_box(controls, ("choose item",))
                return {
                    "status": "choose_item",
                    "action": act,
                    "expected_item": item,
                    "selected_item_id": selected_item_id,
                    "selected_item_name": selected_item_name,
                    "click_box": choose_box,
                    "recommended_wait": ["tick=+1"],
                }

        # Step A: Quantity verification (must NOT skip offer_qty == 0!)
        qty_box = _norm_box(setup.get("qty_input_box")) or _find_control_box(
            controls, ("enter quantity", "...", f"+{want_qty}", "+100", "+10", "+1k", "all")
        )
        if offer_qty is not None:
            if offer_qty != want_qty or offer_qty <= 0:
                return {
                    "status": "set_quantity",
                    "action": act,
                    "qty": want_qty,
                    "target_qty": want_qty,
                    "current_qty": offer_qty,
                    "click_box": qty_box,
                    "recommended_wait": ["tick=+1"],
                }
        elif not draft_fields_present and want_qty > 1 and not bool(setup.get("quantity_set", False)):
            if qty_box is not None:
                return {
                    "status": "set_quantity",
                    "action": act,
                    "qty": want_qty,
                    "target_qty": want_qty,
                    "click_box": qty_box,
                    "recommended_wait": ["tick=+1"],
                }

        # Step B: Price verification (exact price or guide_price +/- bump_pct; must NOT skip offer_price == 0!)
        price_input_box = _norm_box(setup.get("price_input_box")) or _find_control_box(controls, ("enter price", "guide price", "..."))
        plus5_box = _norm_box(setup.get("price_plus_5_box")) or _find_control_box(controls, ("+5%",))
        minus5_box = _norm_box(setup.get("price_minus_5_box")) or _find_control_box(controls, ("-5%",))

        target_price: int | None = None
        if price is not None:
            target_price = max(1, int(price))
        elif guide_price > 0 and int(bump_pct) != 0:
            if act == "buy":
                target_price = max(1, round(guide_price * (1.0 + int(bump_pct) / 100.0)))
            else:
                target_price = max(1, round(guide_price * (1.0 - abs(int(bump_pct)) / 100.0)))

        if offer_price is not None:
            if offer_price <= 0:
                return {
                    "status": "set_price",
                    "action": act,
                    "price": target_price if target_price is not None else price,
                    "target_price": target_price,
                    "current_price": offer_price,
                    "click_box": price_input_box,
                    "recommended_wait": ["tick=+1"],
                }
            if target_price is not None:
                needs_adj = (
                    (offer_price != target_price)
                    if price is not None
                    else ((act == "buy" and offer_price < target_price) or (act == "sell" and offer_price > target_price))
                )
                if needs_adj:
                    big_gap = guide_price > 0 and abs(target_price - offer_price) > max(1, guide_price * 0.06)
                    if price is not None or big_gap:
                        return {
                            "status": "set_price",
                            "action": act,
                            "price": target_price,
                            "target_price": target_price,
                            "current_price": offer_price,
                            "click_box": price_input_box,
                            "recommended_wait": ["tick=+1"],
                        }
                    return {
                        "status": "bump_price",
                        "action": act,
                        "bump_pct": int(bump_pct),
                        "target_price": target_price,
                        "current_price": offer_price,
                        "click_box": plus5_box if act == "buy" else minus5_box,
                        "recommended_wait": ["tick=+1"],
                    }
        elif not draft_fields_present:
            if price is not None and price_input_box is not None:
                return {
                    "status": "set_price",
                    "action": act,
                    "price": int(price),
                    "click_box": price_input_box,
                    "recommended_wait": ["tick=+1"],
                }
            if price is None and int(bump_pct) != 0 and not bool(setup.get("price_bumped", False)):
                bump_box = plus5_box if (act == "buy" and int(bump_pct) > 0) else minus5_box
                if bump_box is not None:
                    return {
                        "status": "set_price",
                        "action": act,
                        "bump_pct": int(bump_pct),
                        "click_box": bump_box,
                        "recommended_wait": ["tick=+1"],
                    }

        # Step C: Confirm offer — verified_draft requires ALL observed draft invariants + live confirm control!
        confirm_box = _norm_box(setup.get("confirm_box")) or _find_control_box(controls, ("confirm",))
        item_verified = (
            selected_item_id is not None
            and selected_item_id > 0
            and (not (item and item.strip()) or _item_matches_selected(str(item), selected_item_id, selected_item_name))
        )
        side_verified = (observed_side == act) if has_offer_type else True
        slot_verified = (
            True
            if (slot is None or "selected_slot" not in setup or setup.get("selected_slot") is None)
            else int(setup["selected_slot"]) == int(slot)
        )
        qty_verified = offer_qty is not None and offer_qty > 0 and offer_qty == want_qty
        price_verified = (
            offer_price is not None
            and offer_price > 0
            and (
                target_price is None
                or (
                    offer_price == target_price
                    if price is not None
                    else ((act == "buy" and offer_price >= target_price) or (act == "sell" and offer_price <= target_price))
                )
            )
        )
        verified_draft = bool(
            draft_fields_present
            and item_verified
            and side_verified
            and slot_verified
            and qty_verified
            and price_verified
            and confirm_box is not None
        )
        final_qty = offer_qty if (offer_qty is not None and offer_qty > 0) else want_qty
        final_price = offer_price if (offer_price is not None and offer_price > 0) else price
        return {
            "status": "confirm",
            "action": act,
            "verified_draft": verified_draft,
            "draft_unverified": not verified_draft,
            "qty": final_qty,
            "price": final_price,
            "click_box": confirm_box,
            "draft": {
                "item_id": selected_item_id if (selected_item_id is not None and selected_item_id > 0) else None,
                "item_name": selected_item_name,
                "offer_type": observed_side,
                "qty": final_qty,
                "price": final_price,
                "guide_price": guide_price if guide_price > 0 else None,
                "total_cost": total_cost,
            },
            "recommended_wait": ["ge_filled", "tick=+2"],
        }

    # offer_status or fallback
    preferred_collect = (
        (collect_to_bank_box or collect_to_inv_box or collect_box)
        if to_bank
        else (collect_to_inv_box or collect_box or collect_to_bank_box)
    )
    return {
        "status": "collect" if ready_slots else "offer_status",
        "action": act,
        "to_bank": bool(to_bank),
        "click_box": preferred_collect or _norm_box(setup.get("back_box")),
        "ready_slots": [int(s.get("slot", 0)) for s in ready_slots],
        "recommended_wait": ["ge_filled", "tick=+2"],
    }


def plan_ge_batch(
    ge_state: dict[str, Any],
    items: list[dict[str, Any]],
    *,
    to_bank: bool = True,
    default_bump_pct: int = 10,
) -> dict[str, Any]:
    """Plan an 8-slot parallel GE shopping/selling batch with automatic collect-to-bank cycling."""
    norm_items: list[dict[str, Any]] = []
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("item") or raw.get("name") or "").strip()
        if not name:
            continue
        act = str(raw.get("action") or "buy").strip().lower()
        if act not in ("buy", "sell"):
            act = "buy"
        norm_items.append(
            {
                "item": name,
                "qty": max(1, int(raw.get("qty", 1) or 1)),
                "price": int(raw["price"]) if raw.get("price") is not None else None,
                "action": act,
            }
        )

    is_open = bool(ge_state.get("open", False))
    mode = str(ge_state.get("mode") or ("overview" if is_open else "closed")).strip().lower()
    slots = [s for s in (ge_state.get("slots") or []) if isinstance(s, dict)]
    setup = ge_state.get("setup") if isinstance(ge_state.get("setup"), dict) else {}

    empty_slots = [s for s in slots if str(s.get("state") or "EMPTY").upper() == "EMPTY"]
    ready_slots = [s for s in slots if str(s.get("state") or "").upper() in _GE_READY_STATES]
    active_slots = [s for s in slots if str(s.get("state") or "").upper() in _GE_ACTIVE_STATES]

    # Match shopping list entries 1-to-1 against live ready / active GE slots
    used_ready: set[int] = set()
    used_active: set[int] = set()
    ready_matched: list[dict[str, Any]] = []
    in_flight: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []

    for entry in norm_items:
        ename = entry["item"].lower()
        matched_slot: dict[str, Any] | None = None
        for idx, s in enumerate(ready_slots):
            if idx in used_ready:
                continue
            sname = str(s.get("item_name") or "").strip().lower()
            if sname and (sname == ename or sname.startswith(ename + "(")):
                used_ready.add(idx)
                matched_slot = s
                break
        if matched_slot is not None:
            ready_matched.append({**entry, "slot": int(matched_slot.get("slot", 0)), "state": matched_slot.get("state")})
            continue

        for idx, s in enumerate(active_slots):
            if idx in used_active:
                continue
            sname = str(s.get("item_name") or "").strip().lower()
            if sname and (sname == ename or sname.startswith(ename + "(")):
                used_active.add(idx)
                matched_slot = s
                break
        if matched_slot is not None:
            in_flight.append(
                {
                    **entry,
                    "slot": int(matched_slot.get("slot", 0)),
                    "state": matched_slot.get("state"),
                    "qty_sold": int(matched_slot.get("qty_sold", 0) or 0),
                    "total_qty": int(matched_slot.get("total_qty", 0) or 0),
                }
            )
            continue

        remaining.append(entry)

    progress = {
        "total": len(norm_items),
        "ready_to_collect": len(ready_slots),
        "in_flight": len(active_slots),
        "remaining": len(remaining),
        "empty_slots": len(empty_slots),
    }
    ready_slot_ids = [int(s.get("slot", 0)) for s in ready_slots]

    base_out: dict[str, Any] = {
        "schema": "osrs-terminal.ge_batch.v1",
        "to_bank": bool(to_bank),
        "default_bump_pct": int(default_bump_pct),
        "progress": progress,
        "ready_slots": ready_slot_ids,
        "in_flight": in_flight,
        "remaining": remaining,
    }

    if not is_open or mode == "closed":
        step = plan_ge_step(ge_state, action="status")
        return {
            **base_out,
            "batch_status": "open_ge",
            "step": step,
            "recommended_wait": ["ge_open"],
        }

    # Collect whenever ready slots exist and either all 8 slots are occupied or no remaining items left
    if ready_slots and (len(empty_slots) == 0 or len(remaining) == 0):
        step = plan_ge_step(ge_state, action="collect", to_bank=to_bank)
        return {
            **base_out,
            "batch_status": "collect",
            "step": step,
            "recommended_wait": list(step.get("recommended_wait") or ["tick=+2"]),
        }

    # Already inside search or offer_setup -> drive active item (or first remaining) to confirm
    if mode in ("search", "offer_setup") and remaining:
        sel_name = str(setup.get("selected_item_name") or "").strip()
        sel_id = setup.get("selected_item_id")
        target_entry = remaining[0]
        if sel_name:
            for cand in remaining:
                if _item_matches_selected(cand["item"], sel_id, sel_name):
                    target_entry = cand
                    break
        step = plan_ge_step(
            ge_state,
            action=target_entry["action"],
            item=target_entry["item"],
            qty=target_entry["qty"],
            price=target_entry["price"],
            bump_pct=int(default_bump_pct) if target_entry["price"] is None else 0,
            to_bank=to_bank,
        )
        return {
            **base_out,
            "batch_status": "place_next",
            "current_item": target_entry,
            "step": step,
            "recommended_wait": list(step.get("recommended_wait") or ["tick=+1"]),
        }

    if empty_slots and remaining:
        target_entry = remaining[0]
        step = plan_ge_step(
            ge_state,
            action=target_entry["action"],
            item=target_entry["item"],
            qty=target_entry["qty"],
            price=target_entry["price"],
            bump_pct=int(default_bump_pct) if target_entry["price"] is None else 0,
            to_bank=to_bank,
        )
        return {
            **base_out,
            "batch_status": "place_next",
            "current_item": target_entry,
            "step": step,
            "recommended_wait": list(step.get("recommended_wait") or ["tick=+1"]),
        }

    if remaining and not empty_slots:
        return {
            **base_out,
            "batch_status": "slots_full",
            "blocked": True,
            "reason": "all_slots_occupied",
            "step": None,
            "recommended_wait": ["ge_filled", "tick=+3"],
        }

    if not remaining and (in_flight or active_slots):
        return {
            **base_out,
            "batch_status": "wait_fills",
            "step": None,
            "recommended_wait": ["ge_filled", "tick=+3"],
        }

    return {
        **base_out,
        "batch_status": "complete",
        "step": None,
        "recommended_wait": [],
    }


def plan_bank_step(
    bank_state: dict[str, Any],
    inv_state: dict[str, Any],
    *,
    action: str,
    item: str | None = None,
    qty: str = "all",
    noted: bool = False,
) -> dict[str, Any]:
    """Plan the next strictly read-only bank interface step."""
    act = str(action).strip().lower()
    if act not in VALID_BANK_ACTIONS:
        raise ValueError(f"Unsupported bank action {action!r}; expected one of {sorted(VALID_BANK_ACTIONS)}")

    is_open = bool(bank_state.get("open", False))
    controls = bank_state.get("controls") if isinstance(bank_state.get("controls"), dict) else {}

    if not is_open:
        return {
            "status": "open_bank",
            "action": act,
            "click_box": None,
            "recommended_wait": ["bank_open"],
        }

    if act == "deposit_all":
        return {
            "status": "deposit_all",
            "action": "deposit_all",
            "click_box": controls.get("deposit_inventory_box"),
            "recommended_wait": ["inv_empty"],
        }

    if act == "deposit_gear":
        return {
            "status": "deposit_gear",
            "action": "deposit_gear",
            "click_box": controls.get("deposit_equipment_box"),
            "recommended_wait": ["tick=+1"],
        }

    if act == "close":
        return {
            "status": "close_bank",
            "action": "close",
            "key": "Escape",
            "click_box": controls.get("close_box"),
            "recommended_wait": ["bank_closed"],
        }

    if act == "deposit":
        inv_list = (
            inv_state
            if isinstance(inv_state, list)
            else (inv_state.get("inventory") if isinstance(inv_state, dict) else [])
        ) or []
        query = (item or "").strip()
        q_low = query.lower()
        matched_inv: dict[str, Any] | None = None
        for it in inv_list:
            if not isinstance(it, dict):
                continue
            nm = str(it.get("name") or "").strip().lower()
            if not nm:
                continue
            if nm == q_low or (q_low and q_low in nm):
                matched_inv = it
                if nm == q_low:
                    break
        if matched_inv is None:
            return {
                "status": "done",
                "action": "deposit",
                "item": query,
                "click_box": None,
                "recommended_wait": [],
            }
        qty_norm = str(qty).strip().lower() or "all"
        desired_mode = qty_norm if qty_norm in ("1", "5", "10", "x", "all") else "all"
        cur_mode = str(bank_state.get("withdraw_mode") or "1").strip().lower()
        if cur_mode != desired_mode:
            mode_box = controls.get(f"qty_{desired_mode}_box")
            if mode_box is None and desired_mode == "all":
                mode_box = controls.get("quantity_all_box") or controls.get("withdraw_all_box") or [251, 294, 36, 36]
            return {
                "status": "set_quantity_mode",
                "action": "deposit",
                "desired_mode": desired_mode,
                "qty": qty_norm,
                "click_box": mode_box,
                "recommended_wait": ["tick=+1"],
            }
        slot_box = matched_inv.get("slot_box")
        slot_idx = matched_inv.get("slot")
        if not (isinstance(slot_box, (list, tuple)) and len(slot_box) == 4):
            if isinstance(slot_idx, int) and 0 <= slot_idx < 28:
                col, row = slot_idx % 4, slot_idx // 4
                slot_box = [563 + col * 42, 213 + row * 36, 36, 32]
            else:
                slot_box = None
        return {
            "status": "click_item",
            "action": "deposit",
            "item": str(matched_inv.get("name") or query),
            "slot": slot_idx,
            "qty": qty_norm,
            "click_box": list(slot_box) if slot_box is not None else None,
            "recommended_wait": ["inv_delta"],
        }

    # act == "withdraw"
    cur_noted = bool(bank_state.get("withdraw_as_note", False))
    if cur_noted != bool(noted):
        return {
            "status": "toggle_note",
            "action": "withdraw",
            "desired_noted": bool(noted),
            "click_box": controls.get("note_toggle_box"),
            "recommended_wait": ["tick=+1"],
        }

    qty_norm = str(qty).strip().lower() or "all"
    desired_mode = qty_norm if qty_norm in ("1", "5", "10", "x", "all") else "x"
    desired_custom_qty: int | None = None
    if desired_mode == "x" and qty_norm.isdigit():
        desired_custom_qty = max(1, int(qty_norm))

    input_prompt = bank_state.get("input_prompt") if isinstance(bank_state.get("input_prompt"), dict) else {}
    prompt_open = bool(input_prompt.get("open", False))
    try:
        prompt_type = int(input_prompt.get("input_type") or 0)
    except (TypeError, ValueError):
        prompt_type = 0
    prompt_title_low = str(input_prompt.get("title") or "").lower()
    is_search_prompt = prompt_open and (
        prompt_type == 11
        or "show items" in prompt_title_low
        or "search" in prompt_title_low
    )
    is_amount_prompt = prompt_open and not is_search_prompt

    if desired_custom_qty is not None and is_amount_prompt:
        return {
            "status": "type_x_quantity",
            "action": "withdraw",
            "desired_x": desired_custom_qty,
            "text": str(desired_custom_qty),
            "key": "Enter",
            "click_box": None,
            "recommended_wait": ["tick=+1"],
        }

    cur_mode = str(bank_state.get("withdraw_mode") or "1").strip().lower()
    if cur_mode != desired_mode:
        return {
            "status": "set_quantity_mode",
            "action": "withdraw",
            "desired_mode": desired_mode,
            "qty": qty_norm,
            "click_box": controls.get(f"qty_{desired_mode}_box"),
            "recommended_wait": ["tick=+1"],
        }

    query = (item or "").strip()
    visible_items = [it for it in (bank_state.get("visible_items") or []) if isinstance(it, dict)]
    matched: dict[str, Any] | None = None
    if query:
        q_low = query.lower()
        for it in visible_items:
            nm = str(it.get("name") or "").lower()
            if nm == q_low or (q_low.isdigit() and str(it.get("id", "")) == q_low):
                matched = it
                break
        if matched is None:
            for it in visible_items:
                if q_low in str(it.get("name") or "").lower():
                    matched = it
                    break
    elif visible_items:
        matched = visible_items[0]

    # Invariant: withdraw_item for custom integer n requires observed withdraw_x_value == n when reported.
    if desired_custom_qty is not None and bank_state.get("withdraw_x_value") is not None:
        stored_x = int(bank_state.get("withdraw_x_value", 0) or 0)
        if stored_x != desired_custom_qty:
            return {
                "status": "configure_x",
                "action": "withdraw",
                "desired_x": desired_custom_qty,
                "current_x": stored_x,
                "qty": qty_norm,
                "noted": bool(noted),
                "item_id": int(matched.get("id", 0) or 0) if matched else None,
                "item_name": str(matched.get("name") or "") if matched else query,
                "click_box": controls.get("qty_x_box") or (matched.get("box") if matched else None),
                "right_click_option": "Set custom quantity",
                "recommended_wait": ["tick=+1"],
            }

    if matched is not None:
        return {
            "status": "withdraw_item",
            "action": "withdraw",
            "item_id": int(matched.get("id", 0) or 0),
            "item_name": str(matched.get("name") or f"Item #{matched.get('id', 0)}"),
            "slot": matched.get("slot"),
            "qty": qty_norm,
            "noted": bool(noted),
            "click_box": matched.get("box"),
            "recommended_wait": ["inv_delta"],
        }

    if query and prompt_open and (is_search_prompt or (prompt_type != 7 and "amount" not in prompt_title_low)):
        return {
            "status": "type_bank_search",
            "action": "withdraw",
            "query": query,
            "text": query,
            "key": "Enter",
            "click_box": None,
            "recommended_wait": ["tick=+1"],
        }

    return {
        "status": "search_bank",
        "action": "withdraw",
        "query": query,
        "click_box": controls.get("search_box"),
        "recommended_wait": ["tick=+1"],
    }


def plan_bank_batch(
    bank_state: dict[str, Any],
    inv_state: dict[str, Any],
    items: list[dict[str, Any]],
    *,
    deposit_first: bool = True,
) -> dict[str, Any]:
    """Plan a multi-item bank loadout preset (deposit unwanted -> withdraw deficits reusing varbit 3960 -> close)."""
    norm_items: list[dict[str, Any]] = []
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("item") or raw.get("name") or "").strip()
        if not name:
            continue
        raw_qty = raw.get("qty", "all")
        if isinstance(raw_qty, str) and raw_qty.strip().lower() == "all":
            qty_val: int | str = "all"
        else:
            try:
                qty_val = max(1, int(raw_qty))
            except (TypeError, ValueError):
                qty_val = "all"
        norm_items.append(
            {
                "item": name,
                "qty": qty_val,
                "noted": bool(raw.get("noted", False)),
            }
        )

    is_open = bool(bank_state.get("open", False))
    withdraw_x_val = int(bank_state.get("withdraw_x_value", 0) or 0)
    inventory = [
        it
        for it in (inv_state.get("inventory") or [])
        if isinstance(it, dict) and int(it.get("id", 0) or 0) > 0 and int(it.get("qty", 1) or 0) > 0
    ]

    if not is_open:
        step = plan_bank_step(bank_state, inv_state, action="deposit_all")
        return {
            "schema": "osrs-terminal.bank_batch.v1",
            "batch_status": "open_bank",
            "deposit_first": bool(deposit_first),
            "withdraw_x_value": withdraw_x_val,
            "step": step,
            "progress": {"done": 0, "remaining": len(norm_items), "total": len(norm_items)},
            "recommended_wait": ["bank_open"],
        }

    def _matches_item_name(inv_entry: dict[str, Any], desired_name: str) -> bool:
        want = desired_name.strip().lower()
        inv_name = str(inv_entry.get("name") or "").strip().lower()
        if not want:
            return False
        if want.isdigit() and str(inv_entry.get("id", "")) == want:
            return True
        return inv_name == want or want in inv_name

    # Deposit unwanted inventory items first when requested
    if deposit_first and inventory:
        unwanted = [
            it for it in inventory if not any(_matches_item_name(it, spec["item"]) for spec in norm_items)
        ]
        if unwanted:
            step = plan_bank_step(bank_state, inv_state, action="deposit_all")
            return {
                "schema": "osrs-terminal.bank_batch.v1",
                "batch_status": "deposit_all",
                "deposit_first": True,
                "withdraw_x_value": withdraw_x_val,
                "unwanted_count": len(unwanted),
                "step": step,
                "progress": {"done": 0, "remaining": len(norm_items), "total": len(norm_items)},
                "recommended_wait": list(step.get("recommended_wait") or ["inv_empty"]),
            }

    # Check each desired item against current inventory counts
    done_count = 0
    deficits: list[tuple[dict[str, Any], int | str, int]] = []
    for spec in norm_items:
        cur_qty = sum(
            int(it.get("qty", it.get("quantity", 1)) or 0)
            for it in inventory
            if _matches_item_name(it, spec["item"])
        )
        want_qty = spec["qty"]
        if want_qty == "all":
            if cur_qty > 0:
                done_count += 1
            else:
                deficits.append((spec, "all", cur_qty))
        else:
            if cur_qty >= int(want_qty):
                done_count += 1
            else:
                deficits.append((spec, int(want_qty) - cur_qty, cur_qty))

    if not deficits:
        step = plan_bank_step(bank_state, inv_state, action="close")
        return {
            "schema": "osrs-terminal.bank_batch.v1",
            "batch_status": "complete",
            "deposit_first": bool(deposit_first),
            "withdraw_x_value": withdraw_x_val,
            "step": step,
            "progress": {"done": len(norm_items), "remaining": 0, "total": len(norm_items)},
            "recommended_wait": ["bank_closed"],
        }

    spec, deficit, cur_qty = deficits[0]
    is_custom_x = isinstance(deficit, int) and str(deficit) not in ("1", "5", "10")
    already_set_x = bool(is_custom_x and withdraw_x_val == deficit)
    step = plan_bank_step(
        bank_state,
        inv_state,
        action="withdraw",
        item=spec["item"],
        qty=str(deficit),
        noted=spec["noted"],
    )
    step["already_set_x"] = already_set_x
    step["withdraw_x_value"] = withdraw_x_val
    return {
        "schema": "osrs-terminal.bank_batch.v1",
        "batch_status": "withdraw_next",
        "deposit_first": bool(deposit_first),
        "withdraw_x_value": withdraw_x_val,
        "already_set_x": already_set_x,
        "current_item": {**spec, "current_qty": cur_qty, "deficit": deficit},
        "step": step,
        "progress": {"done": done_count, "remaining": len(deficits), "total": len(norm_items)},
        "recommended_wait": list(step.get("recommended_wait") or ["tick=+1"]),
    }


def plan_makex_step(
    makex_state: dict[str, Any],
    *,
    item: str | None = None,
) -> dict[str, Any]:
    """Plan the next strictly read-only Make-X (270), Smithing Anvil (312), or Jewellery Mould (446) step."""
    iface = str(makex_state.get("interface") or ("makex" if bool(makex_state.get("open", False)) else "none")).strip().lower()
    if not bool(makex_state.get("open", False)) or iface == "none":
        return {
            "status": "not_open",
            "interface": "none",
            "key": None,
            "matched_item": None,
            "click_box": None,
            "recommended_wait": ["makex_open"],
        }

    items = [it for it in (makex_state.get("items") or []) if isinstance(it, dict)]
    matched: dict[str, Any] | None = None
    query = (item or "").strip()
    if query:
        q_low = query.lower()
        for it in items:
            if str(it.get("key") or "").strip() == query or str(it.get("name") or "").strip().lower() == q_low:
                matched = it
                break
        if matched is None:
            for it in items:
                if q_low in str(it.get("name") or "").lower():
                    matched = it
                    break
        if matched is None:
            return {
                "status": "item_not_found",
                "interface": iface,
                "query": query,
                "key": None,
                "matched_item": None,
                "click_box": None,
                "items": items,
                "recommended_wait": [],
            }
    elif items:
        matched = items[0]

    # Group 312 Smithing Anvil & Group 446 Jewellery Mould (click-to-craft with bar/eligibility check)
    if iface in ("anvil", "jewellery_mould"):
        bar_count = makex_state.get("bar_count")
        qty_mode = makex_state.get("qty_mode")
        if matched is None:
            return {
                "status": "item_not_found",
                "interface": iface,
                "query": query,
                "key": None,
                "matched_item": None,
                "click_box": None,
                "recommended_wait": [],
            }
        bars_req = int(matched.get("bars_required", 0) or 0)
        eligible = matched.get("eligible")
        if eligible is False or (bar_count is not None and bars_req > 0 and int(bar_count) < bars_req):
            return {
                "status": "insufficient_materials",
                "interface": iface,
                "matched_item": matched.get("name"),
                "item_id": matched.get("item_id"),
                "bars_required": bars_req,
                "bar_count": int(bar_count) if bar_count is not None else None,
                "eligible": False,
                "click_box": None,
                "recommended_wait": [],
            }
        return {
            "status": "click_craft",
            "interface": iface,
            "key": None,
            "matched_item": matched.get("name"),
            "item_id": matched.get("item_id"),
            "bars_required": bars_req,
            "bar_count": int(bar_count) if bar_count is not None else None,
            "qty_mode": qty_mode,
            "click_box": _norm_box(matched.get("box")),
            "recommended_wait": ["idle_ticks=3", "inv_delta", "xp_drop"],
        }

    if matched is None:
        return {
            "status": "start_makex",
            "interface": iface,
            "key": "Space",
            "matched_item": None,
            "click_box": None,
            "recommended_wait": ["idle_ticks=3", "inv_delta", "dialogue"],
        }

    is_default = bool(matched.get("is_default_space")) or int(matched.get("index", 1) or 1) == 1
    key = "Space" if is_default else str(matched.get("key") or matched.get("index") or "1")
    return {
        "status": "start_makex",
        "interface": iface,
        "key": key,
        "matched_item": matched.get("name"),
        "item_id": matched.get("item_id"),
        "click_box": _norm_box(matched.get("box")),
        "recommended_wait": ["idle_ticks=3", "inv_delta", "dialogue"],
    }
