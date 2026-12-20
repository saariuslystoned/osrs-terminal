"""Strictly read-only Treasure Trails Clue Scroll (203/205) & 5x5 Sliding Puzzle Solver (306) (v0.3.9).

Deterministic <15ms pure-stdlib 5x5 sliding puzzle solver + clue text/coordinate/map classifier.
Zero input injection, zero client mutation.
"""

from __future__ import annotations

import heapq
import re
from collections import deque
from typing import Any

_COORD_RE = re.compile(
    r"(?P<lat_d>\d{1,2})\s+degrees\s+(?P<lat_m>\d{1,2})\s+minutes\s+(?P<lat_dir>north|south)\s*,?\s*"
    r"(?P<lon_d>\d{1,2})\s+degrees\s+(?P<lon_m>\d{1,2})\s+minutes\s+(?P<lon_dir>east|west)",
    re.IGNORECASE,
)
_ANAGRAM_RE = re.compile(r"anagram reveals who to speak to next:\s*(?P<ana>[A-Za-z ]+)", re.IGNORECASE)


def _norm_box(raw: Any) -> list[int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            return [int(raw[0]), int(raw[1]), int(raw[2]), int(raw[3])]
        except (TypeError, ValueError):
            return None
    return None


def _normalize_5x5_tiles(tiles: list[int]) -> tuple[list[int], int] | None:
    """Normalize 25-element tile list (24 distinct IDs + one -1 empty) into 0..23 + -1."""
    if not isinstance(tiles, (list, tuple)) or len(tiles) != 25:
        return None
    ints = [int(t) for t in tiles]
    empties = [i for i, v in enumerate(ints) if v < 0]
    if len(empties) != 1:
        return None
    non_empty = [v for v in ints if v >= 0]
    if len(set(non_empty)) != 24:
        return None
    sorted_ids = sorted(non_empty)
    id_to_rank = {tid: rank for rank, tid in enumerate(sorted_ids)}
    board = [(-1 if v < 0 else id_to_rank[v]) for v in ints]
    return board, empties[0]


def is_solvable_5x5(board: list[int]) -> bool:
    """Check 5x5 (odd-width) sliding puzzle parity: solvable iff inversion count is even."""
    flat = [v for v in board if v >= 0]
    inv = 0
    for i in range(len(flat)):
        vi = flat[i]
        for j in range(i + 1, len(flat)):
            if vi > flat[j]:
                inv += 1
    return (inv % 2) == 0


def _astar_short_solve(start_board: tuple[int, ...], *, max_expansions: int = 3500) -> list[int] | None:
    goal = tuple(list(range(24)) + [-1])
    if start_board == goal:
        return []

    def _heur(b: tuple[int, ...]) -> int:
        dist = 0
        for idx, val in enumerate(b):
            if val < 0:
                continue
            r1, c1 = divmod(idx, 5)
            r2, c2 = divmod(val, 5)
            dist += abs(r1 - r2) + abs(c1 - c2)
        return dist

    h0 = _heur(start_board)
    if h0 > 18:
        return None

    blank0 = start_board.index(-1)
    pq: list[tuple[int, int, tuple[int, ...], int]] = [(h0, 0, start_board, blank0)]
    g_score: dict[tuple[int, ...], int] = {start_board: 0}
    parent: dict[tuple[int, ...], tuple[tuple[int, ...] | None, int]] = {start_board: (None, -1)}
    expanded = 0

    while pq and expanded < max_expansions:
        _, g, cur, blank = heapq.heappop(pq)
        if g > g_score.get(cur, 10**9):
            continue
        if cur == goal:
            moves: list[int] = []
            node: tuple[int, ...] | None = cur
            while node is not None:
                p_node, clicked_idx = parent[node]
                if clicked_idx >= 0:
                    moves.append(clicked_idx)
                node = p_node
            moves.reverse()
            return moves
        expanded += 1
        br, bc = divmod(blank, 5)
        for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            nr, nc = br + dr, bc + dc
            if 0 <= nr < 5 and 0 <= nc < 5:
                nidx = nr * 5 + nc
                nxt_list = list(cur)
                nxt_list[blank], nxt_list[nidx] = nxt_list[nidx], nxt_list[blank]
                nxt = tuple(nxt_list)
                ng = g + 1
                if ng < g_score.get(nxt, 10**9):
                    g_score[nxt] = ng
                    parent[nxt] = (cur, nidx)
                    heapq.heappush(pq, (ng + _heur(nxt), ng, nxt, nidx))
    return None


class _Constructive5x5Solver:
    """Fast deterministic row-by-row / col-by-col 5x5 sliding puzzle solver (<15ms)."""

    def __init__(self, board: list[int]) -> None:
        self.board = list(board)
        self.blank = self.board.index(-1)
        self.moves: list[int] = []
        self.locked: set[int] = set()

    def _slide(self, tile_idx: int) -> None:
        br, bc = divmod(self.blank, 5)
        tr, tc = divmod(tile_idx, 5)
        if abs(br - tr) + abs(bc - tc) != 1:
            raise RuntimeError(f"Non-adjacent slide {tile_idx} -> {self.blank}")
        self.board[self.blank], self.board[tile_idx] = self.board[tile_idx], self.board[self.blank]
        self.blank = tile_idx
        self.moves.append(tile_idx)

    def _move_blank_to(self, target_idx: int, avoid: set[int]) -> None:
        if self.blank == target_idx:
            return
        blocked = self.locked | avoid
        q: deque[int] = deque([self.blank])
        prev: dict[int, int | None] = {self.blank: None}
        while q:
            cur = q.popleft()
            if cur == target_idx:
                path: list[int] = []
                node: int | None = cur
                while node is not None and node != self.blank:
                    path.append(node)
                    node = prev[node]
                path.reverse()
                for step in path:
                    self._slide(step)
                return
            r, c = divmod(cur, 5)
            for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nr, nc = r + dr, c + dc
                if 0 <= nr < 5 and 0 <= nc < 5:
                    ni = nr * 5 + nc
                    if ni not in blocked and ni not in prev:
                        prev[ni] = cur
                        q.append(ni)
        raise RuntimeError(f"Blank path blocked to {target_idx}")

    def _move_tile_to(self, tile_val: int, dest_idx: int) -> None:
        cur_idx = self.board.index(tile_val)
        if cur_idx == dest_idx:
            return
        # BFS path for the tile itself avoiding locked squares
        q: deque[int] = deque([cur_idx])
        prev: dict[int, int | None] = {cur_idx: None}
        while q:
            u = q.popleft()
            if u == dest_idx:
                break
            r, c = divmod(u, 5)
            for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nr, nc = r + dr, c + dc
                if 0 <= nr < 5 and 0 <= nc < 5:
                    ni = nr * 5 + nc
                    if ni not in self.locked and ni not in prev:
                        prev[ni] = u
                        q.append(ni)
        if dest_idx not in prev:
            raise RuntimeError(f"Tile {tile_val} blocked from {dest_idx}")
        tile_path: list[int] = []
        node: int | None = dest_idx
        while node is not None and node != cur_idx:
            tile_path.append(node)
            node = prev[node]
        tile_path.reverse()

        for nxt in tile_path:
            tpos = self.board.index(tile_val)
            self._move_blank_to(nxt, avoid={tpos})
            self._slide(tpos)

    def _solve_row(self, row: int) -> None:
        # Place first 3 tiles of row directly: cols 0, 1, 2
        for col in range(3):
            target_idx = row * 5 + col
            self._move_tile_to(target_idx, target_idx)
            self.locked.add(target_idx)

        # Last 2 tiles of row: a = row*5 + 3, b = row*5 + 4
        a = row * 5 + 3
        b = row * 5 + 4
        if self.board[a] == a and self.board[b] == b:
            self.locked.add(a)
            self.locked.add(b)
            return

        # Standard 2-tile row tuck: put `a` at (row, 4), then `b` at (row+1, 4), then rotate
        pos_b = row * 5 + 4
        below_b = (row + 1) * 5 + 4
        below_a = (row + 1) * 5 + 3
        # If `b` is stuck in `(row, 3)` or `(row, 4)`, kick it down to row+2 first
        self._move_tile_to(a, pos_b)
        self.locked.add(pos_b)
        if self.board[below_b] != b:
            if self.board.index(b) in (a, below_a):
                # Unlock pos_b temporarily, move b out of the corner, then redo
                self.locked.remove(pos_b)
                self._move_tile_to(b, (row + 2) * 5 + 3)
                self._move_tile_to(a, pos_b)
                self.locked.add(pos_b)
            self._move_tile_to(b, below_b)
        self.locked.add(below_b)
        # Move blank to (row, 3) then slide `a` left and `b` up
        self._move_blank_to(a, avoid=set())
        self.locked.remove(pos_b)
        self.locked.remove(below_b)
        self._slide(pos_b)
        self._slide(below_b)
        self.locked.add(a)
        self.locked.add(b)

    def _solve_bottom_col(self, col: int) -> None:
        # Place bottom-2-row column: top = 3*5 + col, bot = 4*5 + col
        top = 3 * 5 + col
        bot = 4 * 5 + col
        if self.board[top] == top and self.board[bot] == bot:
            self.locked.add(top)
            self.locked.add(bot)
            return

        # Put `top` at (4, col), `bot` at (4, col+1), blank at (3, col), slide top up & bot left
        right_bot = 4 * 5 + (col + 1)
        right_top = 3 * 5 + (col + 1)
        self._move_tile_to(top, bot)
        self.locked.add(bot)
        if self.board[right_bot] != bot:
            if self.board.index(bot) in (top, right_top):
                self.locked.remove(bot)
                self._move_tile_to(bot, 4 * 5 + min(4, col + 2))
                self._move_tile_to(top, bot)
                self.locked.add(bot)
            self._move_tile_to(bot, right_bot)
        self.locked.add(right_bot)
        self._move_blank_to(top, avoid=set())
        self.locked.remove(bot)
        self.locked.remove(right_bot)
        self._slide(bot)
        self._slide(right_bot)
        self.locked.add(top)
        self.locked.add(bot)

    def _solve_final_2x2(self) -> None:
        # Remaining unlocked cells: 18, 19, 23, 24 (BFS over at most 12 states!)
        cells = (18, 19, 23, 24)
        goal = (18, 19, 23, -1)
        start = tuple(self.board[i] for i in cells)
        if start == goal:
            return
        neighbors = {0: (1, 2), 1: (0, 3), 2: (0, 3), 3: (1, 2)}
        q: deque[tuple[int, ...]] = deque([start])
        prev: dict[tuple[int, ...], tuple[tuple[int, ...] | None, int]] = {start: (None, -1)}
        while q:
            cur = q.popleft()
            if cur == goal:
                steps: list[int] = []
                node: tuple[int, ...] | None = cur
                while node is not None:
                    pn, pos = prev[node]
                    if pos >= 0:
                        steps.append(cells[pos])
                    node = pn
                steps.reverse()
                for idx in steps:
                    self._slide(idx)
                return
            bi = cur.index(-1)
            for ni in neighbors[bi]:
                nxt_l = list(cur)
                nxt_l[bi], nxt_l[ni] = nxt_l[ni], nxt_l[bi]
                nxt = tuple(nxt_l)
                if nxt not in prev:
                    prev[nxt] = (cur, ni)
                    q.append(nxt)
        raise RuntimeError("Final 2x2 unsolvable")

    def solve(self) -> list[int]:
        for r in range(3):
            self._solve_row(r)
        for c in range(3):
            self._solve_bottom_col(c)
        self._solve_final_2x2()
        return self.moves


def solve_sliding_puzzle_5x5(tiles: list[int]) -> dict[str, Any]:
    """Solve any solvable OSRS 5x5 Treasure Trails puzzle box deterministically (<15ms)."""
    norm = _normalize_5x5_tiles(tiles)
    if norm is None:
        return {"solvable": False, "solved": False, "moves": [], "total_moves": 0, "error": "invalid_board"}
    board, _ = norm
    if not is_solvable_5x5(board):
        return {"solvable": False, "solved": False, "moves": [], "total_moves": 0, "error": "unsolvable_parity"}

    goal = list(range(24)) + [-1]
    if board == goal:
        return {"solvable": True, "solved": True, "moves": [], "total_moves": 0}

    short = _astar_short_solve(tuple(board))
    if short is not None:
        return {"solvable": True, "solved": False, "moves": short, "total_moves": len(short)}

    moves = _Constructive5x5Solver(board).solve()
    return {"solvable": True, "solved": False, "moves": moves, "total_moves": len(moves)}


def parse_clue_text(text_lines: list[str]) -> dict[str, Any]:
    """Classify clue scroll text into coordinate, anagram, emote, hot_cold, or cryptic."""
    joined = " ".join(str(ln).strip() for ln in text_lines if str(ln).strip())
    low = joined.lower()

    m_coord = _COORD_RE.search(joined)
    if m_coord:
        return {
            "clue_type": "coordinate",
            "text": joined,
            "coordinates": {
                "lat_deg": int(m_coord.group("lat_d")),
                "lat_min": int(m_coord.group("lat_m")),
                "lat_dir": m_coord.group("lat_dir").lower(),
                "lon_deg": int(m_coord.group("lon_d")),
                "lon_min": int(m_coord.group("lon_m")),
                "lon_dir": m_coord.group("lon_dir").lower(),
            },
        }

    m_ana = _ANAGRAM_RE.search(joined)
    if m_ana:
        return {
            "clue_type": "anagram",
            "text": joined,
            "anagram": m_ana.group("ana").strip().upper(),
        }

    if "equip" in low and any(w in low for w in ("bow", "dance", "wave", "cheer", "panic", "salute", "shrug", "spin", "think", "yawn", "cry", "beckon", "jig", "laugh", "raspberry", "clap", "angry", "headbang")):
        return {"clue_type": "emote", "text": joined}
    if "strange device" in low or "hot" in low and "cold" in low:
        return {"clue_type": "hot_cold", "text": joined}
    if "dig" in low:
        return {"clue_type": "dig", "text": joined}
    return {"clue_type": "cryptic", "text": joined}


def plan_clue_step(clue_state: dict[str, Any]) -> dict[str, Any]:
    """Deterministic read-only planner for Clue Scrolls (203/205) & Sliding Puzzle Box (306)."""
    if not bool(clue_state.get("open", False)):
        return {
            "status": "not_open",
            "kind": "none",
            "click_box": None,
            "recommended_wait": [],
        }

    kind = str(clue_state.get("kind") or "none").strip().lower()

    if kind == "puzzle_box":
        puzzle = clue_state.get("puzzle") if isinstance(clue_state.get("puzzle"), dict) else {}
        tiles = puzzle.get("tiles") or []
        tile_boxes = puzzle.get("tile_boxes") or []
        sol = solve_sliding_puzzle_5x5(tiles)
        if not sol["solvable"]:
            return {
                "status": "puzzle_unsolvable",
                "kind": "puzzle_box",
                "error": sol.get("error"),
                "click_box": None,
                "recommended_wait": [],
            }
        if sol["solved"]:
            return {
                "status": "puzzle_solved",
                "kind": "puzzle_box",
                "remaining_moves": 0,
                "click_box": None,
                "recommended_wait": ["tick=+2"],
            }
        moves = sol["moves"]
        nxt_idx = int(moves[0])
        click_box = _norm_box(tile_boxes[nxt_idx]) if (0 <= nxt_idx < len(tile_boxes)) else None
        return {
            "status": "click_puzzle_tile",
            "kind": "puzzle_box",
            "next_tile_index": nxt_idx,
            "click_box": click_box,
            "remaining_moves": len(moves),
            "moves_preview": moves[:20],
            "recommended_wait": ["tick=+1"],
        }

    if kind == "text":
        lines = [str(x) for x in (clue_state.get("text_lines") or []) if str(x).strip()]
        parsed = parse_clue_text(lines)
        return {
            "status": "read_clue_text",
            "kind": "text",
            "clue_type": parsed["clue_type"],
            "text": parsed["text"],
            "parsed": parsed,
            "click_box": None,
            "recommended_wait": [],
        }

    if kind == "map":
        return {
            "status": "read_clue_map",
            "kind": "map",
            "map_widget_id": clue_state.get("map_widget_id"),
            "click_box": None,
            "recommended_wait": [],
        }

    return {
        "status": "not_open",
        "kind": kind,
        "click_box": None,
        "recommended_wait": [],
    }
