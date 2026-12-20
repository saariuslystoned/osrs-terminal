"""Read-only live RuneLite trace tailer + WikiSync loopback WebSocket client.

Works immediately alongside an already-running RuneLite Development instance:
1. Seeks near EOF of the latest `npc-target-*.jsonl` (default last 64 KiB) —
   NEVER loads the full multi-megabyte trace file into memory.
2. Connects read-only to WikiSync on 127.0.0.1:37767..37776 with Origin: http://localhost
   and strips plaintext usernames, loadout names, and any token/secret keys.
"""

from __future__ import annotations

import base64
import glob
import hashlib
import json
import os
import secrets
import socket
import struct
import time
from pathlib import Path
from typing import Any, Iterable

from .models import SKILL_ABBREV_MAP, WorldSnapshot, resolve_area_label

WIKISYNC_HOST = "127.0.0.1"
WIKISYNC_PORT_START = 37767
WIKISYNC_PORT_END = 37776
WS_MAGIC_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

DEFAULT_TRACE_DIRS: tuple[Path, ...] = (
    Path.home()
    / "Library"
    / "Application Support"
    / "FreeRunescape"
    / "RuneLite Development"
    / ".runelite"
    / "freerunescape-traces",
    Path.home() / ".runelite" / "freerunescape-traces",
)

FORBIDDEN_KEY_SUBSTRINGS: tuple[str, ...] = (
    "token",
    "cookie",
    "secret",
    "password",
    "session",
    "authorization",
    "auth",
    "webhook",
    "email",
    "ip_addr",
    "ipaddress",
    "account_hash",
)

IDENTITY_KEYS: frozenset[str] = frozenset(
    {
        "username",
        "rsn",
        "display_name",
        "displayname",
        "player_name",
        "playername",
        "player",
        "account",
        "ip",
    }
)


def _salted_hash(value: str, salt: str) -> str:
    digest = hashlib.sha256(f"{salt}:{value}".encode("utf-8")).hexdigest()
    return digest[:16]


def _is_player_identity_container(node: dict[str, Any]) -> bool:
    """Return True if a dict represents a player/loadout record whose 'name' is an RSN."""
    lower_keys = {str(k).lower() for k in node.keys()}
    if lower_keys & {"skills", "buffs", "loadouts", "world_type", "quests", "achievement_diaries"}:
        return True
    ws_type = str(node.get("_wsType") or "").lower()
    if ws_type in ("player", "getplayer", "usernamechanged"):
        return True
    return False


def sanitize_wikisync_payload(
    payload: Any,
    *,
    include_player_hash: bool = False,
    salt: str | None = None,
) -> Any:
    """Recursively strip plaintext player names/identities and sensitive keys."""
    active_salt = salt if salt is not None else secrets.token_hex(8)
    return _sanitize_node(payload, include_player_hash=include_player_hash, salt=active_salt, parent_is_loadouts=False)


def _sanitize_node(
    node: Any,
    *,
    include_player_hash: bool,
    salt: str,
    parent_is_loadouts: bool,
) -> Any:
    if isinstance(node, list):
        return [
            _sanitize_node(
                item,
                include_player_hash=include_player_hash,
                salt=salt,
                parent_is_loadouts=parent_is_loadouts,
            )
            for item in node
        ]
    if not isinstance(node, dict):
        return node

    strip_name = parent_is_loadouts or _is_player_identity_container(node)
    cleaned: dict[str, Any] = {}
    for key, value in node.items():
        key_str = str(key)
        lower_key = key_str.lower()
        if any(bad in lower_key for bad in FORBIDDEN_KEY_SUBSTRINGS):
            continue
        if lower_key in IDENTITY_KEYS or (strip_name and lower_key == "name"):
            if include_player_hash and isinstance(value, str) and value.strip():
                cleaned["player_hash"] = _salted_hash(value.strip(), salt)
            continue
        cleaned[key_str] = _sanitize_node(
            value,
            include_player_hash=include_player_hash,
            salt=salt,
            parent_is_loadouts=(lower_key == "loadouts"),
        )
    return cleaned


# ---------------------------------------------------------------------------
# Pure-stdlib RFC 6455 WebSocket helpers (loopback only)
# ---------------------------------------------------------------------------


def build_handshake_request(host: str, port: int, path: str = "/") -> tuple[bytes, str]:
    """Build an RFC 6455 Upgrade request with Origin: http://localhost for WikiSync."""
    sec_key = base64.b64encode(os.urandom(16)).decode("ascii")
    lines = [
        f"GET {path} HTTP/1.1",
        f"Host: {host}:{port}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {sec_key}",
        "Sec-WebSocket-Version: 13",
        "Origin: http://localhost",
        "",
        "",
    ]
    return "\r\n".join(lines).encode("ascii"), sec_key


def compute_accept_key(sec_key: str) -> str:
    digest = hashlib.sha1((sec_key + WS_MAGIC_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def verify_handshake_response(raw_response: bytes, sec_key: str) -> bool:
    try:
        header_text = raw_response.decode("latin-1")
    except Exception:
        return False
    lines = header_text.split("\r\n")
    if not lines or "101" not in lines[0]:
        return False
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return (
        headers.get("upgrade", "").lower() == "websocket"
        and headers.get("sec-websocket-accept", "") == compute_accept_key(sec_key)
    )


MAX_WS_PAYLOAD_BYTES = 1024 * 1024


def encode_ws_frame(payload: bytes, *, opcode: int = 0x1, masked: bool = True) -> bytes:
    """Encode a single FIN WebSocket frame."""
    first_byte = 0x80 | (opcode & 0x0F)
    mask_bit = 0x80 if masked else 0x00
    length = len(payload)

    header = bytearray([first_byte])
    if length < 126:
        header.append(mask_bit | length)
    elif length < 65536:
        header.append(mask_bit | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(mask_bit | 127)
        header.extend(struct.pack("!Q", length))

    if masked:
        mask_key = os.urandom(4)
        header.extend(mask_key)
        masked_payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        return bytes(header) + masked_payload
    return bytes(header) + payload


def _recv_exact(sock: socket.socket, count: int, leftover: bytearray | None = None) -> bytes:
    chunks = bytearray()
    if leftover:
        take = min(count, len(leftover))
        chunks.extend(leftover[:take])
        del leftover[:take]
    while len(chunks) < count:
        chunk = sock.recv(count - len(chunks))
        if not chunk:
            raise ConnectionError("Unexpected EOF while reading WebSocket frame")
        chunks.extend(chunk)
    return bytes(chunks)


def recv_ws_frame(sock: socket.socket, leftover: bytearray | None = None) -> tuple[int, bytes]:
    """Read one WebSocket frame, consuming any buffered handshake leftover first."""
    b1, b2 = _recv_exact(sock, 2, leftover)
    opcode = b1 & 0x0F
    is_masked = bool(b2 & 0x80)
    length = b2 & 0x7F
    if length == 126:
        (length,) = struct.unpack("!H", _recv_exact(sock, 2, leftover))
    elif length == 127:
        (raw_length,) = struct.unpack("!Q", _recv_exact(sock, 8, leftover))
        if raw_length >= 2**63:
            raise ConnectionError("WebSocket payload length has the reserved high bit set")
        length = raw_length
    if opcode in (0x8, 0x9, 0xA) and length > 125:
        raise ConnectionError(f"WebSocket control frame length {length} exceeds 125 bytes")
    if length > MAX_WS_PAYLOAD_BYTES:
        raise ConnectionError(f"WebSocket payload {length} exceeds {MAX_WS_PAYLOAD_BYTES} bytes")
    mask_key = _recv_exact(sock, 4, leftover) if is_masked else b""
    payload = _recv_exact(sock, length, leftover) if length > 0 else b""
    if is_masked:
        payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    return opcode, payload


def _read_http_header_and_leftover(sock: socket.socket) -> tuple[bytes, bytearray]:
    buf = bytearray()
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > 16384:
            raise ConnectionError("HTTP handshake header exceeded 16 KiB")
    idx = buf.find(b"\r\n\r\n")
    if idx == -1:
        return bytes(buf), bytearray()
    end = idx + 4
    return bytes(buf[:end]), bytearray(buf[end:])


def probe_wikisync_ports(
    ports: Iterable[int] = range(WIKISYNC_PORT_START, WIKISYNC_PORT_END + 1),
    *,
    timeout: float = 0.2,
) -> list[int]:
    """Scan 127.0.0.1:37767..37776 for listening WikiSync WebSocket servers."""
    open_ports: list[int] = []
    for port in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            if sock.connect_ex((WIKISYNC_HOST, int(port))) == 0:
                open_ports.append(int(port))
    return open_ports


def fetch_wikisync_snapshot(
    port: int,
    *,
    timeout: float = 1.5,
    include_player_hash: bool = False,
) -> dict[str, Any]:
    """Fetch one sanitized GetPlayer snapshot from local WikiSync on 127.0.0.1:<port>."""
    with socket.create_connection((WIKISYNC_HOST, int(port)), timeout=timeout) as sock:
        sock.settimeout(timeout)
        req, sec_key = build_handshake_request(WIKISYNC_HOST, int(port))
        sock.sendall(req)
        raw_resp, leftover = _read_http_header_and_leftover(sock)
        if not verify_handshake_response(raw_resp, sec_key):
            raise ConnectionError(f"Port {port} did not complete a valid WebSocket handshake")

        query = json.dumps({"_wsType": "GetPlayer", "sequenceId": 1}).encode("utf-8")
        sock.sendall(encode_ws_frame(query, opcode=0x1, masked=True))

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            opcode, payload = recv_ws_frame(sock, leftover)
            if opcode == 0x9:  # Ping -> Pong
                sock.sendall(encode_ws_frame(payload, opcode=0xA, masked=True))
                continue
            if opcode == 0x8:  # Close
                raise ConnectionError("WikiSync closed WebSocket before sending payload")
            if opcode == 0x1:  # Text frame
                parsed = json.loads(payload.decode("utf-8"))
                if isinstance(parsed, dict) and parsed.get("_wsType") == "UsernameChanged":
                    continue
                sanitized = sanitize_wikisync_payload(parsed, include_player_hash=include_player_hash)
                return {
                    "host": WIKISYNC_HOST,
                    "port": int(port),
                    "ts_ms": int(time.time() * 1000),
                    "data": sanitized,
                }
        raise TimeoutError(f"Timed out waiting for WikiSync JSON on 127.0.0.1:{port}")


class WikiSyncClient:
    """TTL-cached read-only WikiSync loopback client."""

    def __init__(
        self,
        *,
        ports: Iterable[int] = range(WIKISYNC_PORT_START, WIKISYNC_PORT_END + 1),
        timeout: float = 1.5,
        cache_ttl_sec: float = 5.0,
    ) -> None:
        self._ports = tuple(int(p) for p in ports)
        self._timeout = max(0.2, float(timeout))
        self._cache_ttl = max(0.0, float(cache_ttl_sec))
        self._active_port: int | None = None
        self._cached: dict[str, Any] | None = None
        self._cached_at: float = 0.0
        self._last_error: str | None = None

    def fetch(self, *, force: bool = False) -> dict[str, Any] | None:
        now = time.monotonic()
        if not force and self._cached is not None and (now - self._cached_at) <= self._cache_ttl:
            return self._cached

        ports_to_try: list[int] = []
        if self._active_port is not None:
            ports_to_try.append(self._active_port)
        else:
            ports_to_try = probe_wikisync_ports(self._ports, timeout=min(self._timeout, 0.2))

        for port in ports_to_try:
            try:
                snap = fetch_wikisync_snapshot(port, timeout=self._timeout, include_player_hash=False)
                self._active_port = port
                self._cached = snap
                self._cached_at = now
                self._last_error = None
                return snap
            except Exception as exc:
                self._last_error = str(exc)
                if port == self._active_port:
                    self._active_port = None

        # Retry full scan once if cached active port went away
        if not ports_to_try:
            self._last_error = "No WikiSync port listening on 127.0.0.1:37767..37776"
        return None

    def extract_skills_and_equipment(
        self,
        *,
        item_name_lookup: Any | None = None,
        force: bool = False,
    ) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        """Extract normalized (skills, equipment) from WikiSync payload."""
        snap = self.fetch(force=force)
        if not snap:
            return {}, []
        data = snap.get("data")
        if not isinstance(data, dict):
            return {}, []

        # Support both GetPlayer {"payload": {"loadouts": [...]}} and flat {"skills": ..., "equipment": ...}
        source_obj: dict[str, Any] = data
        payload = data.get("payload")
        if isinstance(payload, dict):
            loadouts = payload.get("loadouts")
            if isinstance(loadouts, list) and loadouts and isinstance(loadouts[0], dict):
                source_obj = loadouts[0]
            else:
                source_obj = payload

        skills: dict[str, dict[str, Any]] = {}
        raw_skills = source_obj.get("skills")
        if isinstance(raw_skills, dict):
            for raw_k, raw_v in raw_skills.items():
                canon = SKILL_ABBREV_MAP.get(str(raw_k).lower(), str(raw_k).title())
                if isinstance(raw_v, dict):
                    lvl = int(raw_v.get("level", 0) or 0)
                    boosted = int(raw_v.get("boosted", lvl) or lvl)
                    xp = int(raw_v["xp"]) if raw_v.get("xp") is not None else None
                    skills[canon] = {"level": lvl, "boosted": boosted, "xp": xp}
                elif isinstance(raw_v, (int, float)):
                    lvl = int(raw_v)
                    skills[canon] = {"level": lvl, "boosted": lvl, "xp": None}

        equipment: list[dict[str, Any]] = []
        raw_eq = source_obj.get("equipment")
        if isinstance(raw_eq, dict):
            for slot_name, item in raw_eq.items():
                if not isinstance(item, dict):
                    continue
                item_id = item.get("id")
                if item_id is None:
                    continue
                iid = int(item_id)
                name = item.get("name")
                if not name and callable(item_name_lookup):
                    name = item_name_lookup(iid)
                equipment.append(
                    {
                        "slot": str(slot_name),
                        "id": iid,
                        "qty": int(item.get("qty", 1) or 1),
                        "name": name or f"Item #{iid}",
                    }
                )
        elif isinstance(raw_eq, list):
            for item in raw_eq:
                if isinstance(item, dict) and item.get("id") is not None:
                    iid = int(item["id"])
                    name = item.get("name")
                    if not name and callable(item_name_lookup):
                        name = item_name_lookup(iid)
                    equipment.append(
                        {
                            "slot": str(item.get("slot", "")),
                            "id": iid,
                            "qty": int(item.get("qty", 1) or 1),
                            "name": name or f"Item #{iid}",
                        }
                    )

        return skills, equipment

    def status_summary(self) -> dict[str, Any]:
        return {
            "available": self._active_port is not None,
            "host": WIKISYNC_HOST,
            "port": self._active_port,
            "last_error": self._last_error,
        }


# ---------------------------------------------------------------------------
# Live RuneLite Development probe trace tailer (seek-near-EOF only!)
# ---------------------------------------------------------------------------


def read_tail_jsonl(path: Path, *, tail_bytes: int = 65536) -> list[dict[str, Any]]:
    """Seek near EOF (last `tail_bytes`) and parse complete JSON lines without reading the whole file."""
    size = path.stat().st_size
    if size <= 0:
        return []
    start = max(0, size - max(1024, int(tail_bytes)))
    with path.open("rb") as handle:
        if start > 0:
            handle.seek(start)
        raw = handle.read()
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if start > 0 and lines:
        # First line after an arbitrary byte seek is likely truncated mid-record.
        lines = lines[1:]
    records: list[dict[str, Any]] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or not stripped.startswith("{"):
            continue
        try:
            obj = json.loads(stripped)
            if isinstance(obj, dict):
                records.append(obj)
        except ValueError:
            continue
    return records


class TraceTailer:
    """Reads the latest RuneLite Development `npc-target-*.jsonl` tail without full-file loads."""

    def __init__(
        self,
        *,
        trace_dir: str | Path | None = None,
        tail_bytes: int = 65536,
    ) -> None:
        self._explicit_dir = Path(trace_dir).expanduser() if trace_dir is not None else None
        self._tail_bytes = max(4096, int(tail_bytes))
        self._last_file: Path | None = None
        self._last_size: int = 0
        self._last_mtime_ms: int | None = None

    def find_latest_trace(self) -> Path | None:
        dirs: tuple[Path, ...] = (self._explicit_dir,) if self._explicit_dir is not None else DEFAULT_TRACE_DIRS
        candidates: list[tuple[float, Path]] = []
        for directory in dirs:
            if not directory.is_dir():
                continue
            for raw_path in glob.glob(str(directory / "npc-target-*.jsonl")):
                p = Path(raw_path)
                try:
                    st = p.stat()
                    if st.st_size > 0:
                        candidates.append((st.st_mtime, p))
                except OSError:
                    continue
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0], reverse=True)
        chosen = candidates[0][1]
        try:
            st = chosen.stat()
            self._last_file = chosen
            self._last_size = st.st_size
            self._last_mtime_ms = int(st.st_mtime * 1000)
        except OSError:
            pass
        return chosen

    def read_snapshot(
        self,
        *,
        area_resolver: Any | None = None,
        npc_name_lookup: Any | None = None,
        loc_name_lookup: Any | None = None,
        item_name_lookup: Any | None = None,
        wikisync_skills: dict[str, dict[str, Any]] | None = None,
        wikisync_equipment: list[dict[str, Any]] | None = None,
    ) -> WorldSnapshot | None:
        path = self.find_latest_trace()
        if path is None:
            return None

        records = read_tail_jsonl(path, tail_bytes=self._tail_bytes)
        if not records:
            return None

        latest_frame: dict[str, Any] | None = None
        last_selection: dict[str, Any] | None = None
        ge_by_slot: dict[int, dict[str, Any]] = {}
        recent_events: list[str] = []
        npc_prev_tile: dict[tuple[int, int], tuple[int, int, int]] = {}
        npc_moved_on_latest: set[tuple[int, int]] = set()

        for rec in records:
            ev = str(rec.get("event") or "sample")
            if ev in ("sample", "menu_opened"):
                latest_frame = rec
                frame_moved: set[tuple[int, int]] = set()
                for raw_npc in rec.get("npcs") or []:
                    if not isinstance(raw_npc, dict):
                        continue
                    nid = int(raw_npc.get("id", 0) or 0)
                    nidx = int(raw_npc.get("index", 0) or 0)
                    wt = raw_npc.get("world_tile")
                    if isinstance(wt, (list, tuple)) and len(wt) >= 2:
                        cur_t = (int(wt[0]), int(wt[1]), int(wt[2]) if len(wt) >= 3 else 0)
                        prev_t = npc_prev_tile.get((nid, nidx))
                        if prev_t is not None and prev_t != cur_t:
                            frame_moved.add((nid, nidx))
                        npc_prev_tile[(nid, nidx)] = cur_t
                npc_moved_on_latest = frame_moved
            if ev == "ge_offer_changed" and rec.get("slot") is not None:
                slot = int(rec["slot"])
                item_id = int(rec.get("item_id", 0) or 0)
                offer = {
                    "slot": slot,
                    "state": str(rec.get("state") or ""),
                    "item_id": item_id,
                    "name": item_name_lookup(item_id) if callable(item_name_lookup) and item_id > 0 else f"Item #{item_id}",
                    "total_qty": int(rec.get("total_quantity", rec.get("total_qty", 0)) or 0),
                    "qty_sold": int(rec.get("quantity_sold", rec.get("qty_sold", 0)) or 0),
                    "price": int(rec.get("price", 0) or 0),
                    "spent": int(rec.get("spent", 0) or 0),
                }
                ge_by_slot[slot] = offer
                recent_events.append(
                    f"[t{rec.get('tick', 0)}] GE slot {slot}: {offer['state']} {offer['name']} "
                    f"({offer['qty_sold']}/{offer['total_qty']} @ {offer['price']}gp)"
                )
            elif ev == "menu_selected":
                action_type = str(rec.get("action_type") or "")
                opt = rec.get("option")
                sel_ent = rec.get("selected_entity") if isinstance(rec.get("selected_entity"), dict) else None
                sel_item = rec.get("selected_inventory_item") if isinstance(rec.get("selected_inventory_item"), dict) else None
                sel_opt = str(opt or (sel_ent.get("option") if sel_ent else "") or (sel_item.get("option") if sel_item else ""))
                sel_target = str((sel_ent.get("kind") if sel_ent else "") or rec.get("target_name") or "")
                is_walk_only = action_type.upper() in ("WALK", "WALK_HERE") or sel_opt.lower() == "walk here"
                last_selection = {
                    "ts_ms": int(rec.get("ts_ms", 0) or 0),
                    "tick": int(rec.get("tick", 0) or 0),
                    "option": sel_opt,
                    "target": sel_target,
                    "type": action_type,
                    "id": int((sel_ent.get("id") if sel_ent else 0) or (sel_item.get("id") if sel_item else 0) or 0),
                    "is_walk_only": is_walk_only,
                }
                if sel_ent:
                    recent_events.append(
                        f"[t{rec.get('tick', 0)}] Click: {sel_ent.get('option') or action_type} ({sel_ent.get('kind')})"
                    )
                elif sel_item:
                    recent_events.append(
                        f"[t{rec.get('tick', 0)}] Inv: {sel_item.get('option') or action_type} item #{sel_item.get('id')}"
                    )
                elif opt:
                    recent_events.append(f"[t{rec.get('tick', 0)}] Click: {opt} ({action_type})")
                elif action_type and action_type != "CANCEL":
                    recent_events.append(f"[t{rec.get('tick', 0)}] Action: {action_type}")
            elif ev == "menu_opened":
                first = rec.get("first_menu_action_type") or ""
                if first:
                    recent_events.append(f"[t{rec.get('tick', 0)}] Menu opened ({first})")

        if latest_frame is None:
            latest_frame = records[-1]

        now_ms = int(time.time() * 1000)
        ts_ms = latest_frame.get("ts_ms")
        stale_ms = max(0, now_ms - int(ts_ms)) if isinstance(ts_ms, (int, float)) else None

        ptile = latest_frame.get("player_tile")
        if isinstance(ptile, (list, tuple)) and len(ptile) >= 2:
            px, py = int(ptile[0]), int(ptile[1])
            plane = int(ptile[2]) if len(ptile) >= 3 else 0
        else:
            px, py, plane = 0, 0, 0

        vitals = latest_frame.get("player_vitals") if isinstance(latest_frame.get("player_vitals"), dict) else {}
        skills = dict(wikisync_skills or {})
        ws_hp = int(skills.get("Hitpoints", {}).get("level", 0) or 0)
        ws_prayer = int(skills.get("Prayer", {}).get("level", 0) or 0)

        hp = int(vitals.get("hp", ws_hp) or ws_hp)
        max_hp = int(vitals.get("base_hp", vitals.get("max_hp", ws_hp)) or ws_hp)
        prayer = int(vitals.get("prayer", ws_prayer) or ws_prayer)
        max_prayer = int(vitals.get("base_prayer", vitals.get("max_prayer", ws_prayer)) or ws_prayer)
        run_energy = int(round(float(vitals.get("run_energy_percent", vitals.get("run_energy", 100)) or 0)))

        interacting_raw = latest_frame.get("interacting_with")
        interacting: str | None = None
        if isinstance(interacting_raw, dict):
            iid = interacting_raw.get("id")
            if iid is not None and callable(npc_name_lookup):
                interacting = npc_name_lookup(int(iid)) or f"NPC #{iid}"
            else:
                interacting = str(latest_frame.get("target_name") or f"NPC #{iid}")
        elif isinstance(interacting_raw, str) and interacting_raw:
            interacting = interacting_raw

        player = {
            "x": px,
            "y": py,
            "plane": plane,
            "hp": hp,
            "max_hp": max_hp,
            "prayer": prayer,
            "max_prayer": max_prayer,
            "run_energy": run_energy,
            "interacting": interacting,
        }

        # Build inventory summary from carried_supplies if present
        inventory: list[dict[str, Any]] = []
        supplies = latest_frame.get("carried_supplies")
        if isinstance(supplies, dict):
            if int(supplies.get("coins", 0) or 0) > 0:
                inventory.append({"slot": 0, "id": 995, "name": "Coins", "qty": int(supplies["coins"])})
            if int(supplies.get("stamina_potion_doses", 0) or 0) > 0:
                inventory.append(
                    {
                        "slot": len(inventory),
                        "id": 12625,
                        "name": "Stamina potion (doses)",
                        "qty": int(supplies["stamina_potion_doses"]),
                    }
                )
            if int(supplies.get("agility_potion_doses", 0) or 0) > 0:
                inventory.append(
                    {
                        "slot": len(inventory),
                        "id": 3032,
                        "name": "Agility potion (doses)",
                        "qty": int(supplies["agility_potion_doses"]),
                    }
                )

        # Normalize NPCs (including v0.2.1 hull_points, in_viewport, is_moving, distance)
        viewport = latest_frame.get("viewport")
        vp_rect: tuple[int, int, int, int] | None = None
        if isinstance(viewport, (list, tuple)) and len(viewport) >= 4:
            vp_rect = (int(viewport[0]), int(viewport[1]), int(viewport[2]), int(viewport[3]))

        def _point_in_vp(pt: list[int] | tuple[int, int]) -> bool:
            if vp_rect is None:
                return True
            vx, vy, vw, vh = vp_rect
            return vx <= int(pt[0]) < vx + vw and vy <= int(pt[1]) < vy + vh

        def _synth_hull_points(hint: Any, bounds: Any) -> list[list[int]]:
            pts: list[list[int]] = []
            seen_pts: set[tuple[int, int]] = set()

            def _add(x: int, y: int) -> None:
                if (x, y) not in seen_pts:
                    seen_pts.add((x, y))
                    pts.append([x, y])

            if isinstance(hint, (list, tuple)) and len(hint) >= 2:
                _add(int(hint[0]), int(hint[1]))
            if isinstance(bounds, (list, tuple)) and len(bounds) >= 4:
                bx, by, bw, bh = int(bounds[0]), int(bounds[1]), int(bounds[2]), int(bounds[3])
                if bw > 0 and bh > 0:
                    cx, cy = bx + bw // 2, by + bh // 2
                    _add(cx, cy)
                    _add(cx, by + max(0, bh // 4))
                    _add(bx + max(0, bw // 4), cy)
                    _add(bx + max(0, (3 * bw) // 4), cy)
            return pts[:5]

        npcs: list[dict[str, Any]] = []
        seen_npc_keys: set[tuple[int, int]] = set()
        target_name = str(latest_frame.get("target_name") or "")
        for raw_npc in latest_frame.get("npcs") or []:
            if not isinstance(raw_npc, dict):
                continue
            nid = int(raw_npc.get("id", 0) or 0)
            nidx = int(raw_npc.get("index", 0) or 0)
            seen_npc_keys.add((nid, nidx))
            wt = raw_npc.get("world_tile") or [0, 0, plane]
            nx, ny, np_ = (
                int(wt[0]),
                int(wt[1]),
                int(wt[2]) if len(wt) >= 3 else plane,
            )
            name = raw_npc.get("name")
            if not name and callable(npc_name_lookup) and nid > 0:
                name = npc_name_lookup(nid)
            if not name:
                name = target_name or f"NPC #{nid}"
            c_hint = raw_npc.get("canvas_geometry_hint")
            hull_bounds = raw_npc.get("canvas_hull_bounds")
            hull_points = _synth_hull_points(c_hint, hull_bounds)
            in_vp = any(_point_in_vp(p) for p in hull_points) if hull_points else False
            dist = max(abs(nx - px), abs(ny - py)) if (px != 0 or py != 0) else 0
            npc_rec: dict[str, Any] = {
                "id": nid,
                "index": nidx,
                "name": name,
                "x": nx,
                "y": ny,
                "plane": np_,
                "tile": [nx, ny, np_],
                "distance": dist,
                "canvas_point": c_hint,
                "clickbox": hull_bounds,
                "hull_points": hull_points,
                "in_viewport": in_vp,
                "is_moving": (nid, nidx) in npc_moved_on_latest,
            }
            if raw_npc.get("orientation") is not None:
                npc_rec["orientation"] = int(raw_npc["orientation"])
            npcs.append(npc_rec)

        # Normalize objects & ground items from object_options, entity_options, tracked_tile
        objects: list[dict[str, Any]] = []
        seen_obj_keys: set[tuple[int, int, int]] = set()
        ground_items: list[dict[str, Any]] = []

        for raw_obj in latest_frame.get("object_options") or []:
            if not isinstance(raw_obj, dict):
                continue
            oid = int(raw_obj.get("id", 0) or 0)
            wt = raw_obj.get("world_tile")
            ox = int(wt[0]) if isinstance(wt, list) and len(wt) >= 2 else px
            oy = int(wt[1]) if isinstance(wt, list) and len(wt) >= 2 else py
            op = int(wt[2]) if isinstance(wt, list) and len(wt) >= 3 else plane
            key = (oid, ox, oy)
            if key in seen_obj_keys:
                continue
            seen_obj_keys.add(key)
            name = loc_name_lookup(oid) if callable(loc_name_lookup) and oid > 0 else f"Object #{oid}"
            objects.append(
                {
                    "id": oid,
                    "name": name,
                    "x": ox,
                    "y": oy,
                    "plane": op,
                    "tile": [ox, oy, op],
                    "actions": [raw_obj["option"]] if raw_obj.get("option") else [],
                }
            )

        for raw_ent in latest_frame.get("entity_options") or []:
            if not isinstance(raw_ent, dict):
                continue
            kind = str(raw_ent.get("kind") or "")
            wt = raw_ent.get("world_tile")
            ex = int(wt[0]) if isinstance(wt, list) and len(wt) >= 2 else px
            ey = int(wt[1]) if isinstance(wt, list) and len(wt) >= 2 else py
            ep = int(wt[2]) if isinstance(wt, list) and len(wt) >= 3 else plane
            if kind == "ground_item":
                gid = int(raw_ent.get("id", 0) or 0)
                name = item_name_lookup(gid) if callable(item_name_lookup) and gid > 0 else f"Item #{gid}"
                ground_items.append(
                    {"id": gid, "name": name, "qty": 1, "x": ex, "y": ey, "plane": ep, "tile": [ex, ey, ep]}
                )
            elif kind == "object":
                oid = int(raw_ent.get("id", 0) or 0)
                key = (oid, ex, ey)
                if key not in seen_obj_keys:
                    seen_obj_keys.add(key)
                    name = loc_name_lookup(oid) if callable(loc_name_lookup) and oid > 0 else f"Object #{oid}"
                    objects.append(
                        {
                            "id": oid,
                            "name": name,
                            "x": ex,
                            "y": ey,
                            "plane": ep,
                            "tile": [ex, ey, ep],
                            "actions": [raw_ent["option"]] if raw_ent.get("option") else [],
                        }
                    )

        tracked = latest_frame.get("tracked_tile")
        if isinstance(tracked, dict):
            tile_str = str(tracked.get("tile") or "")
            parts = tile_str.split(",")
            if len(parts) == 3 and all(p.lstrip("-").isdigit() for p in parts):
                tx, ty, tp = int(parts[0]), int(parts[1]), int(parts[2])
            else:
                tx, ty, tp = px, py, plane
            for gid_raw in tracked.get("ground_item_ids") or []:
                gid = int(gid_raw)
                name = item_name_lookup(gid) if callable(item_name_lookup) and gid > 0 else f"Item #{gid}"
                ground_items.append(
                    {"id": gid, "name": name, "qty": 1, "x": tx, "y": ty, "plane": tp, "tile": [tx, ty, tp]}
                )
            for tobj in tracked.get("objects") or []:
                if not isinstance(tobj, dict) or tobj.get("id") is None:
                    continue
                oid = int(tobj["id"])
                key = (oid, tx, ty)
                if key not in seen_obj_keys:
                    seen_obj_keys.add(key)
                    name = loc_name_lookup(oid) if callable(loc_name_lookup) and oid > 0 else f"Object #{oid}"
                    objects.append(
                        {
                            "id": oid,
                            "name": name,
                            "x": tx,
                            "y": ty,
                            "plane": tp,
                            "tile": [tx, ty, tp],
                            "actions": [],
                            "canvas_point": tobj.get("clickbox_hint"),
                        }
                    )

        # Menu entries synthesized from named_options + entity_options + object_options
        menu_entries: list[dict[str, Any]] = []
        for opt in latest_frame.get("named_options") or []:
            if isinstance(opt, dict):
                menu_entries.append(
                    {
                        "option": str(opt.get("option") or ""),
                        "target": target_name or f"NPC #{opt.get('id', '')}",
                        "type": str(opt.get("action_type") or ""),
                        "id": int(opt.get("id", 0) or 0),
                    }
                )
        for ent in latest_frame.get("entity_options") or []:
            if isinstance(ent, dict):
                menu_entries.append(
                    {
                        "option": str(ent.get("option") or ""),
                        "target": str(ent.get("kind") or ""),
                        "type": str(ent.get("action_type") or ""),
                        "id": int(ent.get("id", 0) or 0),
                    }
                )

        menu = {
            "open": bool(latest_frame.get("menu_open", False)),
            "box": latest_frame.get("menu_box"),
            "first_action": latest_frame.get("first_menu_action_type"),
            "entries": menu_entries,
        }

        window = {
            "canvas_size": latest_frame.get("canvas_size"),
            "viewport": latest_frame.get("viewport"),
            "origin": latest_frame.get("awt_canvas_origin_in_window"),
            "focus_owner": latest_frame.get("awt_focus_owner"),
            "camera_yaw_pitch": latest_frame.get("camera_yaw_pitch"),
        }

        area = area_resolver(px, py, plane) if callable(area_resolver) else resolve_area_label(px, py, plane)
        raw_ptr = latest_frame.get("client_pointer")
        client_pointer = (
            [int(raw_ptr[0]), int(raw_ptr[1])]
            if isinstance(raw_ptr, (list, tuple)) and len(raw_ptr) >= 2
            else None
        )

        return WorldSnapshot(
            source="live-trace",
            connected=True,
            logged_in=bool(latest_frame.get("logged_in", False)),
            stale_ms=stale_ms,
            tick=int(latest_frame.get("tick", 0) or 0),
            world=None,
            area_label=area,
            player=player,
            skills=skills,
            inventory=inventory,
            equipment=list(wikisync_equipment or []),
            ge_offers=[ge_by_slot[k] for k in sorted(ge_by_slot)],
            npcs=npcs,
            objects=objects,
            ground_items=ground_items,
            menu=menu,
            dialogue={"open": False, "speaker": None, "text": None, "options": []},
            window=window,
            recent_events=recent_events[-12:],
            client_pointer=client_pointer,
            last_selection=last_selection,
        )

    def status_summary(self) -> dict[str, Any]:
        return {
            "available": self._last_file is not None,
            "file": self._last_file.name if self._last_file else None,
            "size_bytes": self._last_size,
            "mtime_ms": self._last_mtime_ms,
            "tail_bytes": self._tail_bytes,
        }


_LOCKED_DOOR_PHRASES: tuple[str, ...] = (
    "door is locked",
    "gate is locked",
    "this door is locked",
    "this gate is locked",
    "it's locked",
    "it is locked",
    "appears to be locked",
    "seems to be locked",
    "securely closed",
    "firmly shut",
    "bolted shut",
    "tightly shut",
    "locked from the other side",
    "barred from the other side",
    "needs a key",
    "need a key",
    "can't open this",
    "cannot open this",
    "cannot be opened",
    "won't open",
    "will not open",
    "won't budge",
)


def classify_locked_door_chat(messages: list[Any] | None) -> dict[str, Any]:
    """Inspect recent OSRS chat messages for locked/blocked door or gate rejections."""
    for raw in reversed(list(messages or [])):
        txt = str(raw.get("text") if isinstance(raw, dict) else raw or "").strip()
        if not txt:
            continue
        low = txt.lower()
        for phrase in _LOCKED_DOOR_PHRASES:
            if phrase in low:
                return {
                    "locked_door": True,
                    "matched_phrase": phrase,
                    "message": txt,
                    "tick": raw.get("tick") if isinstance(raw, dict) else None,
                }
    return {
        "locked_door": False,
        "matched_phrase": None,
        "message": None,
        "tick": None,
    }
