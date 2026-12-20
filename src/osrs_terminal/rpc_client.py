"""Loopback-only HTTP + SSE client for RuneLiteRpcPlugin (127.0.0.1:37800..37809).

Strictly read-only. Never prints, logs, or exposes bearer tokens.
"""

from __future__ import annotations

import http.client
import json
import math
import os
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

from .dialogue import normalize_dialogue
from .models import WorldSnapshot, compute_inventory_meta, resolve_area_label

RPC_HOST = "127.0.0.1"
RPC_PORT_START = 37800
RPC_PORT_END = 37809
ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
MAX_RPC_BODY_BYTES = 1024 * 1024
MAX_SSE_LINE_BYTES = 1024 * 1024
MAX_VARS_PER_QUERY = 256
_NON_FINITE_TOKENS = frozenset({"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"})


def _non_finite_token(value: Any) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, str) and value.strip().lower() in _NON_FINITE_TOKENS:
        return True
    return False


def _finite_vital(value: Any, *, default: int = 0, round_value: bool = False) -> int:
    """Parse a snapshot vital. Non-finite numbers become default instead of crashing."""
    if value is None or value is False or value == "":
        return default
    if _non_finite_token(value):
        return default
    if round_value:
        number = float(value)
        if not math.isfinite(number):
            return default
        return int(round(number))
    return int(value)


def _finite_coord(value: Any, *, what: str) -> int:
    if isinstance(value, bool) or value is None or _non_finite_token(value):
        raise ValueError(f"non-finite {what}")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"non-finite {what}")
        return int(value)
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError as exc:
            raise ValueError(f"invalid {what}") from exc
        if not math.isfinite(number):
            raise ValueError(f"non-finite {what}")
        return int(number)
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid {what}") from exc

DEFAULT_DISCOVERY_PATHS: tuple[Path, ...] = (
    Path.home()
    / "Library"
    / "Application Support"
    / "FreeRunescape"
    / "RuneLite Development"
    / ".runelite"
    / "osrs-terminal-rpc.json",
    Path.home() / ".runelite" / "osrs-terminal-rpc.json",
)


@dataclass(frozen=True)
class RpcEndpoint:
    """Resolved loopback RPC endpoint metadata (token kept private)."""

    host: str
    port: int
    discovery_path: str | None = None
    pid: int | None = None
    started_at_ms: int | None = None
    schema: str = "osrs-terminal.rpc.v1"


def _validate_loopback_url(rpc_url: str) -> tuple[str, int]:
    parsed = urllib.parse.urlparse(rpc_url)
    if parsed.scheme not in ("http",):
        raise ValueError(f"Unsupported RPC URL scheme (must be http://127.0.0.1:<port>): {parsed.scheme!r}")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(f"Refusing non-loopback RPC host: {host!r}")
    port = parsed.port or RPC_PORT_START
    if not (1 <= port <= 65535):
        raise ValueError(f"Invalid RPC port: {port}")
    return ("127.0.0.1", port)


def _read_discovery_file(path: Path) -> tuple[RpcEndpoint, str] | None:
    try:
        if not path.is_file():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        port = int(raw["port"])
        token = str(raw["token"]).strip()
        if not token or not (1 <= port <= 65535):
            return None
        endpoint = RpcEndpoint(
            host=RPC_HOST,
            port=port,
            discovery_path=str(path),
            pid=int(raw["pid"]) if raw.get("pid") is not None else None,
            started_at_ms=int(raw["started_at_ms"]) if raw.get("started_at_ms") is not None else None,
            schema=str(raw.get("schema") or "osrs-terminal.rpc.v1"),
        )
        return endpoint, token
    except Exception:
        return None


class RuneLiteRpcClient:
    """Read-only loopback HTTP/SSE client for RuneLiteRpcPlugin."""

    def __init__(
        self,
        *,
        rpc_url: str | None = None,
        token: str | None = None,
        discovery_paths: Iterable[str | Path] | None = None,
        timeout: float = 1.5,
    ) -> None:
        self._explicit_url = rpc_url
        self._explicit_token = token
        self._discovery_paths: tuple[Path, ...] = (
            tuple(Path(p).expanduser() for p in discovery_paths)
            if discovery_paths is not None
            else DEFAULT_DISCOVERY_PATHS
        )
        self._timeout = max(0.2, float(timeout))
        self._endpoint: RpcEndpoint | None = None
        self._token: str = ""
        self._last_error: str | None = None
        if rpc_url is not None:
            host, port = _validate_loopback_url(rpc_url)
            self._endpoint = RpcEndpoint(host=host, port=port)
            if token:
                self._token = token

    def __repr__(self) -> str:
        port = self._endpoint.port if self._endpoint else None
        return f"RuneLiteRpcClient(host={RPC_HOST!r}, port={port!r}, has_token={bool(self._token)})"

    @property
    def endpoint(self) -> RpcEndpoint | None:
        return self._endpoint

    @property
    def last_error(self) -> str | None:
        return self._last_error

    def discover(self) -> RpcEndpoint | None:
        """Discover a local RuneLiteRpcPlugin instance via explicit URL or discovery JSON."""
        if self._explicit_url is not None:
            host, port = _validate_loopback_url(self._explicit_url)
            token = self._explicit_token or self._token
            disc_path: str | None = None
            if not token:
                for p in self._discovery_paths:
                    found = _read_discovery_file(p)
                    if found is not None:
                        ep, tok = found
                        if ep.port == port or not token:
                            token = tok
                            disc_path = ep.discovery_path
                            if ep.port == port:
                                break
            self._endpoint = RpcEndpoint(host=host, port=port, discovery_path=disc_path)
            self._token = token
            return self._endpoint

        # Prefer newest valid discovery file whose PID (if present) is alive
        candidates: list[tuple[float, RpcEndpoint, str]] = []
        for path in self._discovery_paths:
            found = _read_discovery_file(path)
            if found is None:
                continue
            ep, tok = found
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = 0.0
            candidates.append((mtime, ep, tok))
        candidates.sort(key=lambda item: item[0], reverse=True)

        for _, ep, tok in candidates:
            if ep.pid is not None and not _pid_is_alive(ep.pid):
                continue
            self._endpoint = ep
            self._token = tok
            return ep

        # Fallback to newest candidate even if PID check didn't match (e.g., synthetic tests)
        if candidates:
            _, ep, tok = candidates[0]
            self._endpoint = ep
            self._token = tok
            return ep

        self._endpoint = None
        self._token = ""
        return None

    def _headers(self, *, accept: str = "application/json") -> dict[str, str]:
        hdrs = {
            "Accept": accept,
            "Origin": "http://localhost",
            "User-Agent": "osrs-terminal/0.1",
        }
        if self._token:
            hdrs["Authorization"] = f"Bearer {self._token}"
        return hdrs

    def _get_json(self, path: str) -> dict[str, Any]:
        if self._endpoint is None:
            self.discover()
        if self._endpoint is None:
            raise ConnectionError("No RuneLiteRpcPlugin endpoint discovered")

        conn = http.client.HTTPConnection(self._endpoint.host, self._endpoint.port, timeout=self._timeout)
        try:
            conn.request("GET", path, headers=self._headers())
            resp = conn.getresponse()
            body = resp.read(MAX_RPC_BODY_BYTES + 1)
            if len(body) > MAX_RPC_BODY_BYTES:
                raise ConnectionError(f"RPC response on {path} exceeds {MAX_RPC_BODY_BYTES} bytes")
            if resp.status == 401 or resp.status == 403:
                raise PermissionError(f"RuneLiteRpcPlugin rejected request ({resp.status}) on {path}")
            if resp.status != 200:
                raise ConnectionError(f"RuneLiteRpcPlugin HTTP {resp.status} on {path}")
            data = json.loads(body.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"Unexpected non-object JSON response on {path}")
            self._last_error = None
            return data
        except Exception as exc:
            self._last_error = str(exc)
            raise
        finally:
            conn.close()

    def is_available(self) -> bool:
        """Return True if a RuneLiteRpcPlugin loopback server responds healthy."""
        try:
            self.discover()
            if self._endpoint is None:
                return False
            res = self.health()
            return bool(res.get("ok", False))
        except Exception:
            return False

    def health(self) -> dict[str, Any]:
        return self._get_json("/v1/health")

    def snapshot(self) -> dict[str, Any]:
        return self._get_json("/v1/snapshot")

    def skills(self) -> dict[str, Any]:
        """Read the lightweight live skill endpoint when supported."""
        return self._get_json("/v1/skills")

    def entities(
        self,
        radius: int = 20,
        *,
        actionable: bool = True,
        name: str | None = None,
        tile: tuple[int, int, int] | None = None,
        limit: int = 64,
    ) -> dict[str, Any]:
        r = max(1, min(int(radius), 104))
        lim = max(1, min(int(limit), 256))
        params: dict[str, str] = {
            "radius": str(r),
            "actionable": "true" if actionable else "false",
            "limit": str(lim),
        }
        if name is not None and name.strip():
            params["name"] = name.strip()
        if tile is not None and len(tile) >= 3:
            params["tile"] = f"{int(tile[0])},{int(tile[1])},{int(tile[2])}"
        return self._get_json(f"/v1/entities?{urllib.parse.urlencode(params)}")

    def collision(self, radius: int = 16) -> dict[str, Any]:
        r = max(1, min(int(radius), 52))
        return self._get_json(f"/v1/collision?radius={r}")

    def player(self) -> dict[str, Any]:
        return self._get_json("/v1/player")

    def dialogue(self) -> dict[str, Any]:
        return self._get_json("/v1/dialogue")

    def menu(self) -> dict[str, Any]:
        return self._get_json("/v1/menu")

    def inventory(self) -> dict[str, Any]:
        return self._get_json("/v1/inventory")

    def ge(self) -> dict[str, Any]:
        return self._get_json("/v1/ge")

    def bank(self, *, name: str | None = None) -> dict[str, Any]:
        if name is not None and name.strip():
            qs = urllib.parse.urlencode({"name": name.strip()})
            return self._get_json(f"/v1/bank?{qs}")
        return self._get_json("/v1/bank")

    def makex(self) -> dict[str, Any]:
        return self._get_json("/v1/makex")

    def spells(self) -> dict[str, Any]:
        return self._get_json("/v1/spells")

    def prayer(self) -> dict[str, Any]:
        return self._get_json("/v1/prayer")

    def equipment(self) -> dict[str, Any]:
        return self._get_json("/v1/equipment")

    def poh(self) -> dict[str, Any]:
        return self._get_json("/v1/poh")

    def ui_modals(self, *, world: int | None = None) -> dict[str, Any]:
        if world is not None:
            qs = urllib.parse.urlencode({"world": int(world)})
            return self._get_json(f"/v1/ui-modals?{qs}")
        return self._get_json("/v1/ui-modals")

    def travel_ui(self) -> dict[str, Any]:
        return self._get_json("/v1/travel-ui")

    def farming_state(self) -> dict[str, Any]:
        return self._get_json("/v1/farming-state")

    def shop(self) -> dict[str, Any]:
        return self._get_json("/v1/shop")

    def clue(self) -> dict[str, Any]:
        return self._get_json("/v1/clue")

    def quests(
        self,
        *,
        name: str | None = None,
        state: str | None = None,
    ) -> dict[str, Any]:

        params: dict[str, str] = {}
        if name is not None and name.strip():
            params["name"] = name.strip()
        if state is not None and state.strip():
            params["state"] = state.strip().upper()
        if params:
            return self._get_json(f"/v1/quests?{urllib.parse.urlencode(params)}")
        return self._get_json("/v1/quests")

    def combat(self) -> dict[str, Any]:
        return self._get_json("/v1/combat")


    def varbits(self, ids: Iterable[int]) -> dict[str, Any]:
        clean_ids: list[str] = []
        seen: set[int] = set()
        for raw_id in ids:
            vid = int(raw_id)
            if vid < 0:
                raise ValueError(f"Varbit ID must be non-negative, got {vid}")
            if vid not in seen:
                seen.add(vid)
                clean_ids.append(str(vid))
        if len(clean_ids) > 64:
            raise ValueError(f"Expected at most 64 distinct varbit IDs, got {len(clean_ids)}")
        if not clean_ids:
            return {"schema": "osrs-terminal.rpc.v1", "tick": 0, "varbits": {}}
        return self._get_json(f"/v1/varbits?ids={','.join(clean_ids)}")

    def vars(
        self,
        varbits: Iterable[int] | None = None,
        varps: Iterable[int] | None = None,
    ) -> dict[str, Any]:
        """Batch-read up to 256 combined varbit/varp IDs via GET /v1/vars."""
        clean_varbits: list[str] = []
        seen_vb: set[int] = set()
        for raw_id in (varbits or ()):
            if isinstance(raw_id, bool):
                raise ValueError(f"Varbit ID must be an integer, got {raw_id!r}")
            vid = int(raw_id)
            if vid < 0:
                raise ValueError(f"Varbit ID must be non-negative, got {vid}")
            if vid not in seen_vb:
                seen_vb.add(vid)
                clean_varbits.append(str(vid))

        clean_varps: list[str] = []
        seen_vp: set[int] = set()
        for raw_id in (varps or ()):
            if isinstance(raw_id, bool):
                raise ValueError(f"Varp ID must be an integer, got {raw_id!r}")
            vid = int(raw_id)
            if vid < 0:
                raise ValueError(f"Varp ID must be non-negative, got {vid}")
            if vid not in seen_vp:
                seen_vp.add(vid)
                clean_varps.append(str(vid))

        total = len(clean_varbits) + len(clean_varps)
        if total > MAX_VARS_PER_QUERY:
            raise ValueError(
                f"Expected at most {MAX_VARS_PER_QUERY} combined varbit+varp IDs, got {total}"
            )
        if total == 0:
            return {
                "schema": "osrs-terminal.rpc.v1",
                "ts_ms": int(time.time() * 1000),
                "tick": 0,
                "logged_in": False,
                "session_id": None,
                "varbits": {},
                "varps": {},
            }

        params: dict[str, str] = {}
        if clean_varbits:
            params["varbits"] = ",".join(clean_varbits)
        if clean_varps:
            params["varps"] = ",".join(clean_varps)
        qs = urllib.parse.urlencode(params, safe=",")
        return self._get_json(f"/v1/vars?{qs}")

    def varbit_diffs(self, since_tick: int = 0, limit: int = 50) -> dict[str, Any]:
        st = max(0, int(since_tick))
        lim = max(1, min(int(limit), 200))
        qs = urllib.parse.urlencode({"since_tick": st, "limit": lim})
        return self._get_json(f"/v1/varbit-diffs?{qs}")

    def project(self, tiles: Iterable[tuple[int, int] | tuple[int, int, int]]) -> dict[str, Any]:
        formatted: list[str] = []
        for t in tiles:
            if not isinstance(t, (tuple, list)) or len(t) not in (2, 3):
                raise ValueError(f"Invalid tile tuple: {t!r}")
            if len(t) == 2:
                formatted.append(f"{int(t[0])},{int(t[1])}")
            else:
                formatted.append(f"{int(t[0])},{int(t[1])},{int(t[2])}")
        if not formatted or len(formatted) > 32:
            raise ValueError(f"Expected 1..32 tiles to project, got {len(formatted)}")
        spec = urllib.parse.quote(";".join(formatted), safe=",;")
        return self._get_json(f"/v1/project?tiles={spec}")

    def iter_events(
        self,
        *,
        max_events: int | None = None,
        timeout: float = 5.0,
    ) -> Iterator[dict[str, Any]]:
        """Yield parsed SSE events from GET /v1/events (strictly read-only)."""
        if self._endpoint is None:
            self.discover()
        if self._endpoint is None:
            raise ConnectionError("No RuneLiteRpcPlugin endpoint discovered")

        conn = http.client.HTTPConnection(self._endpoint.host, self._endpoint.port, timeout=max(0.2, float(timeout)))
        try:
            conn.request("GET", "/v1/events", headers=self._headers(accept="text/event-stream"))
            resp = conn.getresponse()
            if resp.status != 200:
                raise ConnectionError(f"RuneLiteRpcPlugin SSE HTTP {resp.status}")

            event_name = "message"
            data_lines: list[str] = []
            event_id: str | None = None
            emitted = 0

            while True:
                raw_line = resp.readline(MAX_SSE_LINE_BYTES + 1)
                if len(raw_line) > MAX_SSE_LINE_BYTES:
                    raise ConnectionError(f"SSE line exceeds {MAX_SSE_LINE_BYTES} bytes")
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    if data_lines:
                        raw_data = "\n".join(data_lines)
                        try:
                            payload: Any = json.loads(raw_data)
                        except ValueError:
                            payload = raw_data
                        yield {"event": event_name, "id": event_id, "data": payload}
                        emitted += 1
                        if max_events is not None and emitted >= max_events:
                            break
                    event_name = "message"
                    data_lines = []
                    event_id = None
                    continue
                if line.startswith(":"):
                    continue
                if ":" in line:
                    field_name, field_val = line.split(":", 1)
                    field_val = field_val.lstrip(" ")
                else:
                    field_name, field_val = line, ""
                if field_name == "event":
                    event_name = field_val or "message"
                elif field_name == "data":
                    data_lines.append(field_val)
                elif field_name == "id":
                    event_id = field_val
        finally:
            conn.close()

    def status_summary(self) -> dict[str, Any]:
        """Return safe non-secret diagnostic metadata for health()."""
        ep = self._endpoint
        return {
            "configured": ep is not None,
            "host": ep.host if ep else RPC_HOST,
            "port": ep.port if ep else None,
            "discovery_file": Path(ep.discovery_path).name if (ep and ep.discovery_path) else None,
            "schema": ep.schema if ep else None,
            "last_error": self._last_error,
        }

    def close(self) -> None:
        return None


RpcClient = RuneLiteRpcClient


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _normalize_tile_entity(raw: dict[str, Any], *, player_xy: tuple[int, int] | None = None) -> dict[str, Any]:
    out = dict(raw)
    tile = raw.get("tile") or raw.get("world_tile")
    if isinstance(tile, (list, tuple)) and len(tile) >= 2:
        out.setdefault("x", int(tile[0]))
        out.setdefault("y", int(tile[1]))
        out.setdefault("plane", int(tile[2]) if len(tile) >= 3 else 0)
    elif "x" in raw and "y" in raw:
        out["x"] = int(raw["x"])
        out["y"] = int(raw["y"])
        out.setdefault("plane", 0)

    # Preserve v0.2.1 moving-NPC & hull geometry fields cleanly
    raw_hull = raw.get("hull_points")
    if isinstance(raw_hull, list):
        pts: list[list[int]] = []
        for pt in raw_hull:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                pts.append([int(pt[0]), int(pt[1])])
        out["hull_points"] = pts
    if "in_viewport" in raw and raw["in_viewport"] is not None:
        out["in_viewport"] = bool(raw["in_viewport"])
    if "is_moving" in raw and raw["is_moving"] is not None:
        out["is_moving"] = bool(raw["is_moving"])
    if "orientation" in raw and raw["orientation"] is not None:
        out["orientation"] = int(raw["orientation"])
    if "distance" in raw and raw["distance"] is not None:
        out["distance"] = int(raw["distance"])
    elif player_xy is not None and player_xy != (0, 0) and "x" in out and "y" in out:
        out["distance"] = max(abs(int(out["x"]) - player_xy[0]), abs(int(out["y"]) - player_xy[1]))
    if "ha_price" in raw and raw["ha_price"] is not None:
        out["ha_price"] = int(raw["ha_price"])
    return out


def rpc_snapshot_to_world(
    raw_snap: dict[str, Any],
    *,
    raw_entities: dict[str, Any] | None = None,
    area_resolver: Any | None = None,
    recent_events: list[str] | None = None,
) -> WorldSnapshot:
    """Convert a RuneLiteRpcPlugin /v1/snapshot (+ optional /v1/entities) payload to WorldSnapshot."""
    now_ms = int(time.time() * 1000)
    ts_ms = raw_snap.get("ts_ms")
    stale_ms = max(0, now_ms - int(ts_ms)) if isinstance(ts_ms, (int, float)) else 0

    raw_player = raw_snap.get("player") if isinstance(raw_snap.get("player"), dict) else {}
    tile = raw_player.get("tile")
    if isinstance(tile, (list, tuple)) and len(tile) >= 2:
        px = _finite_coord(tile[0], what="player x")
        py = _finite_coord(tile[1], what="player y")
        plane = _finite_coord(tile[2], what="player plane") if len(tile) >= 3 else 0
    else:
        px = _finite_coord(raw_player.get("x", 0) or 0, what="player x")
        py = _finite_coord(raw_player.get("y", 0) or 0, what="player y")
        plane = _finite_coord(raw_player.get("plane", 0) or 0, what="player plane")

    player = {
        "x": px,
        "y": py,
        "plane": plane,
        "hp": _finite_vital(raw_player.get("hp", 0)),
        "max_hp": _finite_vital(raw_player.get("max_hp", 0)),
        "prayer": _finite_vital(raw_player.get("prayer", 0)),
        "max_prayer": _finite_vital(raw_player.get("max_prayer", 0)),
        "run_energy": _finite_vital(raw_player.get("run_energy", 0), round_value=True),
        "interacting": raw_player.get("interacting"),
    }
    if "animation" in raw_player:
        player["animation"] = raw_player["animation"]
    if "destination" in raw_player:
        player["destination"] = raw_player["destination"]
    if "dest_remaining" in raw_player:
        dr = raw_player["dest_remaining"]
        player["dest_remaining"] = None if dr is None or _non_finite_token(dr) else int(dr)
    else:
        dest = raw_player.get("destination")
        if isinstance(dest, (list, tuple)) and len(dest) >= 2 and (px != 0 or py != 0):
            player["dest_remaining"] = max(
                abs(_finite_coord(dest[0], what="destination x") - px),
                abs(_finite_coord(dest[1], what="destination y") - py),
            )
        elif "destination" in raw_player:
            player["dest_remaining"] = None
    if "is_running" in raw_player and raw_player["is_running"] is not None:
        player["is_running"] = bool(raw_player["is_running"])
    if "is_idle" in raw_player and raw_player["is_idle"] is not None:
        player["is_idle"] = bool(raw_player["is_idle"])
    if "idle_ticks" in raw_player and raw_player["idle_ticks"] is not None:
        player["idle_ticks"] = int(raw_player["idle_ticks"])

    raw_skills = raw_snap.get("skills") if isinstance(raw_snap.get("skills"), dict) else {}
    skills: dict[str, dict[str, Any]] = {}
    for k, v in raw_skills.items():
        if isinstance(v, dict):
            skills[str(k)] = {
                "level": int(v.get("level", 0) or 0),
                "boosted": int(v.get("boosted", v.get("level", 0)) or 0),
                "xp": int(v.get("xp", 0) or 0) if v.get("xp") is not None else None,
            }
        elif isinstance(v, (int, float)):
            skills[str(k)] = {"level": int(v), "boosted": int(v), "xp": None}

    raw_menu = raw_snap.get("menu") if isinstance(raw_snap.get("menu"), dict) else {}
    entries = raw_menu.get("entries") if isinstance(raw_menu.get("entries"), list) else []
    first_action = raw_menu.get("first_action")
    first_entry = raw_menu.get("first_entry") if isinstance(raw_menu.get("first_entry"), dict) else None
    if not first_action and first_entry:
        first_action = first_entry.get("type") or first_entry.get("option")
    if not first_action and entries and isinstance(entries[0], dict):
        first_action = entries[0].get("type") or entries[0].get("option")
    menu: dict[str, Any] = {
        "open": bool(raw_menu.get("open", False)),
        "box": raw_menu.get("box"),
        "first_action": first_action,
        "entries": entries,
    }
    if first_entry is not None:
        menu["first_entry"] = dict(first_entry)

    raw_dlg = raw_snap.get("dialogue") if isinstance(raw_snap.get("dialogue"), dict) else {}
    dialogue = normalize_dialogue(raw_dlg)

    raw_win = raw_snap.get("window") if isinstance(raw_snap.get("window"), dict) else {}
    window: dict[str, Any] = {
        "canvas_size": raw_win.get("canvas_size"),
        "viewport": raw_win.get("viewport"),
        "origin": raw_win.get("origin") or raw_win.get("canvas_origin_in_window"),
        "focus_owner": raw_win.get("focus_owner"),
        "camera_yaw_pitch": raw_win.get("camera_yaw_pitch"),
    }
    for extra_key in ("screen_origin", "window_bounds", "stretched_size", "input_ready", "stretched"):
        if extra_key in raw_win:
            window[extra_key] = raw_win[extra_key]

    raw_ptr = raw_snap.get("client_pointer")
    client_pointer = (
        [int(raw_ptr[0]), int(raw_ptr[1])]
        if isinstance(raw_ptr, (list, tuple)) and len(raw_ptr) >= 2
        else None
    )
    raw_sel = raw_snap.get("last_selection")
    last_selection = dict(raw_sel) if isinstance(raw_sel, dict) else None

    raw_prompt = raw_snap.get("input_prompt") if isinstance(raw_snap.get("input_prompt"), dict) else {}
    input_prompt = {
        "open": bool(raw_prompt.get("open", False)),
        "input_type": int(raw_prompt.get("input_type", 0) or 0),
        "title": str(raw_prompt.get("title") or ""),
        "value": str(raw_prompt.get("value") or ""),
    }

    recent_chat = [dict(c) for c in (raw_snap.get("recent_chat") or []) if isinstance(c, dict)]
    dismissible_npcs = [_normalize_tile_entity(d) for d in (raw_snap.get("dismissible_npcs") or []) if isinstance(d, dict)]

    raw_combat = raw_snap.get("combat") if isinstance(raw_snap.get("combat"), dict) else {}
    combat: dict[str, Any] = {
        "in_combat": bool(raw_combat.get("in_combat", False)),
        "attackers": [_normalize_tile_entity(a) for a in (raw_combat.get("attackers") or []) if isinstance(a, dict)],
        "recent_hitsplats": [dict(h) for h in (raw_combat.get("recent_hitsplats") or []) if isinstance(h, dict)],
    }
    if "special_attack_pct" in raw_combat and raw_combat["special_attack_pct"] is not None:
        combat["special_attack_pct"] = int(raw_combat["special_attack_pct"])
    if "special_attack_enabled" in raw_combat and raw_combat["special_attack_enabled"] is not None:
        combat["special_attack_enabled"] = bool(raw_combat["special_attack_enabled"])
    if "spec_orb_box" in raw_combat:
        combat["spec_orb_box"] = raw_combat["spec_orb_box"]
    if "auto_retaliate" in raw_combat and raw_combat["auto_retaliate"] is not None:
        combat["auto_retaliate"] = bool(raw_combat["auto_retaliate"])
    if "autocast_spell" in raw_combat and raw_combat["autocast_spell"] is not None:
        combat["autocast_spell"] = int(raw_combat["autocast_spell"])
    if "autocast_boxes" in raw_combat and isinstance(raw_combat["autocast_boxes"], list):
        combat["autocast_boxes"] = list(raw_combat["autocast_boxes"])
    if "autocast_picker_spells" in raw_combat and isinstance(raw_combat["autocast_picker_spells"], list):
        combat["autocast_picker_spells"] = list(raw_combat["autocast_picker_spells"])

    ent_src = raw_entities if isinstance(raw_entities, dict) else raw_snap
    pxy = (px, py) if (px != 0 or py != 0) else None
    npcs = [_normalize_tile_entity(n, player_xy=pxy) for n in (ent_src.get("npcs") or []) if isinstance(n, dict)]
    objects = [_normalize_tile_entity(o, player_xy=pxy) for o in (ent_src.get("objects") or []) if isinstance(o, dict)]
    ground_items = [_normalize_tile_entity(g, player_xy=pxy) for g in (ent_src.get("ground_items") or []) if isinstance(g, dict)]

    area = area_resolver(px, py, plane) if callable(area_resolver) else resolve_area_label(px, py, plane)

    inventory = [dict(it) for it in (raw_snap.get("inventory") or []) if isinstance(it, dict)]
    raw_inv_meta = raw_snap.get("inventory_meta")
    inventory_meta = dict(raw_inv_meta) if isinstance(raw_inv_meta, dict) else compute_inventory_meta(inventory)
    active_tab = int(raw_snap["active_tab"]) if raw_snap.get("active_tab") is not None else None
    tabs = dict(raw_snap["tabs"]) if isinstance(raw_snap.get("tabs"), dict) else {}
    recent_xp_drops = [dict(x) for x in (raw_snap.get("recent_xp_drops") or []) if isinstance(x, dict)]
    raw_makex = raw_snap.get("makex") if isinstance(raw_snap.get("makex"), dict) else {}
    makex = {
        "open": bool(raw_makex.get("open", False)),
        "title": str(raw_makex.get("title") or ""),
        "items": [dict(it) for it in (raw_makex.get("items") or []) if isinstance(it, dict)],
    }
    recent_varbit_diffs = [dict(d) for d in (raw_snap.get("recent_varbit_diffs") or []) if isinstance(d, dict)]
    ui_modals = dict(raw_snap["ui_modals"]) if isinstance(raw_snap.get("ui_modals"), dict) else {}

    return WorldSnapshot(
        source="rpc",
        connected=True,
        logged_in=bool(raw_snap.get("logged_in", False)),
        stale_ms=stale_ms,
        tick=int(raw_snap.get("tick", 0) or 0),
        world=int(raw_snap["world"]) if raw_snap.get("world") is not None else None,
        area_label=area,
        player=player,
        skills=skills,
        inventory=inventory,
        equipment=list(raw_snap.get("equipment") or []),
        ge_offers=list(raw_snap.get("ge_offers") or []),
        npcs=npcs,
        objects=objects,
        ground_items=ground_items,
        menu=menu,
        dialogue=dialogue,
        window=window,
        recent_events=list(recent_events or []),
        client_pointer=client_pointer,
        last_selection=last_selection,
        input_prompt=input_prompt,
        recent_chat=recent_chat,
        dismissible_npcs=dismissible_npcs,
        combat=combat,
        inventory_meta=inventory_meta,
        active_tab=active_tab,
        tabs=tabs,
        recent_xp_drops=recent_xp_drops,
        makex=makex,
        recent_varbit_diffs=recent_varbit_diffs,
        ui_modals=ui_modals,
        safe_poh=raw_snap.get("safe_poh") is True,
    )
