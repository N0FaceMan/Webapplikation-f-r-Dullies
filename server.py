"""Lokaler Entwicklungsserver mit Live-Proxy für die RaceRoom-Rangliste.

Start: python server.py
Aufruf: http://127.0.0.1:8000/index_erweitert.html
"""

from __future__ import annotations

import json
import re
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


HOST = "127.0.0.1"
PORT = 8000
RACEROOM_ORIGIN = "https://game.raceroomracing.com"
RANKINGS_PAGE = f"{RACEROOM_ORIGIN}/multiplayer-rankings"
CACHE_SECONDS = 60

_client_config: dict[str, str | int] | None = None
_leaderboard_cache: tuple[float, dict[str, object]] | None = None


def _request_bytes(url: str, *, data: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[bytes, dict[str, str]]:
    request_headers = {"User-Agent": "Lenzburg-Dashboard/1.0", **(headers or {})}
    request = Request(url, data=data, headers=request_headers, method="POST" if data is not None else "GET")
    with urlopen(request, timeout=20) as response:
        return response.read(), dict(response.headers.items())


def _discover_client_config() -> dict[str, str | int]:
    global _client_config
    if _client_config:
        return _client_config

    page, _ = _request_bytes(RANKINGS_PAGE)
    page_text = page.decode("utf-8")
    script_match = re.search(r'<script[^>]+src="([^"]+\.js)"', page_text)
    if not script_match:
        raise RuntimeError("RaceRoom-JavaScript wurde nicht gefunden.")

    script_url = script_match.group(1)
    if script_url.startswith("/"):
        script_url = RACEROOM_ORIGIN + script_url
    bundle, _ = _request_bytes(script_url)
    bundle_text = bundle.decode("utf-8")

    rankings_page_match = re.search(r"\{RankingsPage:", bundle_text)
    rankings_position = rankings_page_match.start() if rankings_page_match else -1
    rankings_section = bundle_text[rankings_position:rankings_position + 2500]
    world_function_match = re.search(
        r":await ([A-Za-z_$][\w$]*)\(t\)",
        rankings_section,
    )
    endpoint_match = None
    if world_function_match:
        world_function = re.escape(world_function_match.group(1))
        endpoint_match = re.search(
            rf"\b{world_function}=e=>[A-Za-z_$][\w$]*\(`(/iapi/[a-f0-9]+)`",
            bundle_text,
        )
    version_match = re.search(r"xr:`([a-f0-9]+)`", bundle_text)
    mask_match = re.search(
        r"n\[e\]\^=(\d+)\+e\*(\d+)&255",
        bundle_text,
    )
    if not endpoint_match or not version_match or not mask_match:
        raise RuntimeError("RaceRoom-Live-Konfiguration konnte nicht gelesen werden.")

    _client_config = {
        "endpoint": RACEROOM_ORIGIN + endpoint_match.group(1),
        "version": version_match.group(1),
        "maskBase": int(mask_match.group(1)),
        "maskStep": int(mask_match.group(2)),
    }
    return _client_config


def _read_varint(data: bytes, position: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while position < len(data):
        byte = data[position]
        position += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, position
        shift += 7
        if shift > 63:
            break
    raise ValueError("Ungültige Protobuf-Varint-Zahl.")


def _read_fields(data: bytes):
    position = 0
    while position < len(data):
        key, position = _read_varint(data, position)
        field_number = key >> 3
        wire_type = key & 7
        if wire_type == 0:
            value, position = _read_varint(data, position)
        elif wire_type == 2:
            length, position = _read_varint(data, position)
            value = data[position:position + length]
            position += length
        elif wire_type == 1:
            value = data[position:position + 8]
            position += 8
        elif wire_type == 5:
            value = data[position:position + 4]
            position += 4
        else:
            raise ValueError(f"Nicht unterstützter Protobuf-Wire-Type: {wire_type}")
        yield field_number, wire_type, value


def _decode_text(value: bytes) -> str:
    return value.decode("utf-8", errors="replace")


def _decode_driver(data: bytes) -> dict[str, object]:
    integer_fields = {
        1: "position",
        2: "userId",
        7: "racesCompleted",
        8: "activityPoints",
    }
    text_fields = {
        3: "userName",
        4: "displayName",
        5: "rating",
        6: "reputation",
        9: "countryCode",
        10: "countryName",
        11: "team",
        12: "avatarUrl",
    }
    driver: dict[str, object] = {}

    for field_number, wire_type, value in _read_fields(data):
        if wire_type == 0 and field_number in integer_fields:
            driver[integer_fields[field_number]] = value
        elif wire_type == 0 and field_number == 13:
            driver["isVerified"] = bool(value)
        elif wire_type == 2 and field_number in text_fields:
            driver[text_fields[field_number]] = _decode_text(value)

    for numeric_field in ("rating", "reputation"):
        if numeric_field in driver:
            try:
                driver[numeric_field] = float(driver[numeric_field])
            except (TypeError, ValueError):
                driver[numeric_field] = None
    return driver


def _decode_leaderboard(payload: bytes, mask_base: int, mask_step: int) -> dict[str, object]:
    decoded = bytearray(payload)
    for index in range(min(128, len(decoded))):
        decoded[index] ^= (mask_base + index * mask_step) & 0xFF

    results: list[dict[str, object]] = []
    metadata: dict[str, object] = {}
    for field_number, wire_type, value in _read_fields(bytes(decoded)):
        if field_number == 1 and wire_type == 2:
            results.append(_decode_driver(value))
        elif wire_type == 0 and field_number in {2, 3, 4}:
            metadata[{2: "total", 3: "page", 4: "pageSize"}[field_number]] = value

    if not results:
        raise RuntimeError("RaceRoom hat keine Ranglisteneinträge geliefert.")
    return {"results": results, **metadata}


def _fetch_leaderboard() -> dict[str, object]:
    global _client_config
    config = _discover_client_config()
    body = json.dumps({"page": 1, "pageSize": 10, "search": "", "team": ""}).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "x-locale": "de",
        "x-timezone-offset": "-60",
        "xr": config["version"],
    }
    payload, response_headers = _request_bytes(config["endpoint"], data=body, headers=headers)

    if response_headers.get("x-version-mismatch"):
        _client_config = None
        config = _discover_client_config()
        headers["xr"] = config["version"]
        payload, _ = _request_bytes(config["endpoint"], data=body, headers=headers)

    leaderboard = _decode_leaderboard(
        payload,
        int(config["maskBase"]),
        int(config["maskStep"]),
    )
    leaderboard["updatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    leaderboard["source"] = RANKINGS_PAGE
    return leaderboard


class DashboardHandler(SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        # Entwicklungsdateien nie im Browser-Cache festhalten. Dadurch werden
        # Änderungen an CSS und JavaScript nach einem normalen Reload sichtbar.
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def do_GET(self) -> None:
        if self.path.split("?", 1)[0] == "/api/raceroom-leaderboard":
            self._serve_leaderboard()
            return
        super().do_GET()

    def _serve_leaderboard(self) -> None:
        global _leaderboard_cache
        try:
            now = time.time()
            if not _leaderboard_cache or now - _leaderboard_cache[0] > CACHE_SECONDS:
                _leaderboard_cache = (now, _fetch_leaderboard())
            self._send_json(200, _leaderboard_cache[1])
        except (HTTPError, URLError, RuntimeError, ValueError) as error:
            self._send_json(502, {"error": str(error)})

    def _send_json(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    directory = Path(__file__).resolve().parent
    handler = lambda *args, **kwargs: DashboardHandler(*args, directory=str(directory), **kwargs)
    print(f"Dashboard läuft unter http://{HOST}:{PORT}/index_erweitert.html")
    ThreadingHTTPServer((HOST, PORT), handler).serve_forever()
