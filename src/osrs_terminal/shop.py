"""Strictly read-only NPC Shop (Widget 300 / 300:16) planner (v0.3.9).

Supports Buy-1 / Buy-5 / Buy-10 / Buy-50 and Sell-1 / Sell-5 / Sell-10 / Sell-50
with stock detection and exact slot hitboxes. Python 3.12 stdlib only.
"""

from __future__ import annotations

from typing import Any

VALID_SHOP_ACTIONS: frozenset[str] = frozenset({"buy", "sell"})
SHOP_STEP_SIZES: tuple[int, ...] = (50, 10, 5, 1)


def _norm_box(raw: Any) -> list[int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            return [int(raw[0]), int(raw[1]), int(raw[2]), int(raw[3])]
        except (TypeError, ValueError):
            return None
    return None


def _choose_step_qty(qty: int, explicit_mode: int | None) -> int:
    if explicit_mode is not None and int(explicit_mode) in SHOP_STEP_SIZES:
        return int(explicit_mode)
    want = max(1, int(qty))
    for step in SHOP_STEP_SIZES:
        if want >= step:
            return step
    return 1


def plan_shop_step(
    shop_state: dict[str, Any],
    *,
    action: str = "buy",
    item: str,
    qty: int = 1,
    buy_mode: int | None = None,
) -> dict[str, Any]:
    """Plan the next strictly read-only NPC shop Buy/Sell step (1/5/10/50)."""
    act = str(action or "buy").strip().lower()
    if act not in VALID_SHOP_ACTIONS:
        raise ValueError(f"Unsupported shop action {action!r}; expected one of {sorted(VALID_SHOP_ACTIONS)}")

    if not bool(shop_state.get("open", False)):
        return {
            "status": "open_shop",
            "action": act,
            "item": str(item or "").strip(),
            "click_box": None,
            "recommended_wait": ["tick=+2"],
        }

    items = [it for it in (shop_state.get("items") or []) if isinstance(it, dict)]
    query = str(item or "").strip()
    q_low = query.lower()
    want_qty = max(1, int(qty))

    matched: dict[str, Any] | None = None
    if q_low:
        for it in items:
            nm = str(it.get("name") or "").strip().lower()
            if nm == q_low or (q_low.isdigit() and str(it.get("item_id", "")) == q_low):
                matched = it
                break
        if matched is None:
            for it in items:
                if q_low in str(it.get("name") or "").strip().lower():
                    matched = it
                    break

    if matched is None:
        return {
            "status": "item_not_found",
            "action": act,
            "item": query,
            "title": str(shop_state.get("title") or ""),
            "available": [str(it.get("name") or "") for it in items[:16]],
            "click_box": None,
            "recommended_wait": [],
        }

    stock = int(matched.get("qty", 0) or 0)
    name = str(matched.get("name") or f"Item #{matched.get('item_id', 0)}")
    slot = int(matched.get("slot", 0) or 0)
    iid = int(matched.get("item_id", 0) or 0)

    if act == "buy" and stock <= 0:
        return {
            "status": "out_of_stock",
            "action": act,
            "slot": slot,
            "item_id": iid,
            "item_name": name,
            "stock": 0,
            "click_box": None,
            "recommended_wait": ["tick=+5"],
        }

    effective_want = min(want_qty, stock) if (act == "buy" and stock > 0) else want_qty
    step_qty = _choose_step_qty(effective_want, buy_mode)
    verb = "Buy" if act == "buy" else "Sell"
    return {
        "status": "buy_item" if act == "buy" else "sell_item",
        "action": act,
        "title": str(shop_state.get("title") or ""),
        "slot": slot,
        "item_id": iid,
        "item_name": name,
        "stock": stock,
        "qty_requested": want_qty,
        "step_qty": step_qty,
        "option": f"{verb} {step_qty}",
        "click_box": _norm_box(matched.get("box")),
        "recommended_wait": ["inv_delta"],
    }
