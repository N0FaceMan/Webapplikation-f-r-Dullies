"""Lokaler Entwicklungsserver mit API-Proxys für das Dashboard.

Start: python server.py
Aufruf: http://127.0.0.1:8000/index_erweitert.html
"""

from __future__ import annotations

import base64
import json
import os
import random
import re
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen


HOST = "127.0.0.1"
PORT = 8000
RACEROOM_ORIGIN = "https://game.raceroomracing.com"
RANKINGS_PAGE = f"{RACEROOM_ORIGIN}/multiplayer-rankings"
CACHE_SECONDS = 60
REDDIT_TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
REDDIT_SEARCH_URL = "https://oauth.reddit.com/search"
REDDIT_MAX_RESULTS = 100
GIPHY_SEARCH_URL = "https://api.giphy.com/v1/gifs/search"
GIPHY_CACHE_SECONDS = 600

_client_config: dict[str, str | int] | None = None
_leaderboard_cache: tuple[float, dict[str, object]] | None = None
_reddit_token_cache: tuple[float, str] | None = None
_giphy_cache: dict[str, tuple[float, list[dict[str, str]]]] = {}


class ConfigurationError(RuntimeError):
    """Eine lokale Konfiguration fehlt oder ist unvollständig."""


def _request_bytes(url: str, *, data: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[bytes, dict[str, str]]:
    request_headers = {"User-Agent": "Lenzburg-Dashboard/1.0", **(headers or {})}
    request = Request(url, data=data, headers=request_headers, method="POST" if data is not None else "GET")
    with urlopen(request, timeout=20) as response:
        return response.read(), dict(response.headers.items())


def _load_local_environment() -> None:
    """Lädt einfache KEY=VALUE-Einträge aus .env, ohne vorhandene Variablen zu überschreiben."""
    env_path = Path(__file__).resolve().with_name(".env")
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and value and not os.environ.get(key):
            os.environ[key] = value


def _reddit_credentials() -> tuple[str, str, str]:
    _load_local_environment()
    client_id = os.environ.get("REDDIT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("REDDIT_CLIENT_SECRET", "").strip()
    user_agent = os.environ.get("REDDIT_USER_AGENT", "").strip()

    if not client_id or not client_secret or not user_agent:
        raise ConfigurationError(
            "Der Reddit-App-Zugang ist noch nicht eingerichtet. "
            "Bitte .env.example als .env kopieren und die drei REDDIT_-Werte ergänzen."
        )
    return client_id, client_secret, user_agent


def _reddit_access_token() -> tuple[str, str]:
    global _reddit_token_cache
    now = time.time()
    client_id, client_secret, user_agent = _reddit_credentials()

    if _reddit_token_cache and _reddit_token_cache[0] > now + 30:
        return _reddit_token_cache[1], user_agent

    encoded_credentials = base64.b64encode(
        f"{client_id}:{client_secret}".encode("utf-8")
    ).decode("ascii")
    payload, _ = _request_bytes(
        REDDIT_TOKEN_URL,
        data=urlencode({"grant_type": "client_credentials"}).encode("utf-8"),
        headers={
            "Authorization": f"Basic {encoded_credentials}",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": user_agent,
        },
    )
    token_data = json.loads(payload.decode("utf-8"))
    access_token = str(token_data.get("access_token", "")).strip()
    if not access_token:
        raise RuntimeError("Reddit hat kein gültiges App-Token zurückgegeben.")

    try:
        lifetime = max(60, int(token_data.get("expires_in", 3600)))
    except (TypeError, ValueError):
        lifetime = 3600
    _reddit_token_cache = (now + lifetime, access_token)
    return access_token, user_agent


def _reddit_post(post: dict[str, object]) -> dict[str, object]:
    permalink = str(post.get("permalink") or "")
    reddit_url = f"https://www.reddit.com{permalink}" if permalink.startswith("/") else permalink
    excerpt = re.sub(r"\s+", " ", str(post.get("selftext") or "")).strip()
    if len(excerpt) > 360:
        excerpt = excerpt[:357].rstrip() + "…"

    return {
        "id": str(post.get("id") or ""),
        "title": str(post.get("title") or "Ohne Titel"),
        "subreddit": str(post.get("subreddit_name_prefixed") or post.get("subreddit") or "Reddit"),
        "author": str(post.get("author") or "[gelöscht]"),
        "score": int(post.get("score") or 0),
        "comments": int(post.get("num_comments") or 0),
        "createdUtc": float(post.get("created_utc") or 0),
        "permalink": reddit_url,
        "externalUrl": str(post.get("url_overridden_by_dest") or reddit_url),
        "excerpt": excerpt,
    }


def _fetch_reddit_posts(query: str) -> dict[str, object]:
    access_token, user_agent = _reddit_access_token()
    parameters = urlencode({
        "q": query,
        "sort": "relevance",
        "t": "all",
        "limit": REDDIT_MAX_RESULTS,
        "type": "link",
        "raw_json": 1,
    })
    payload, _ = _request_bytes(
        f"{REDDIT_SEARCH_URL}?{parameters}",
        headers={
            "Authorization": f"bearer {access_token}",
            "User-Agent": user_agent,
        },
    )
    response = json.loads(payload.decode("utf-8"))
    children = response.get("data", {}).get("children", [])
    results = [
        _reddit_post(entry.get("data", {}))
        for entry in children
        if isinstance(entry, dict) and isinstance(entry.get("data"), dict)
    ]
    return {
        "query": query,
        "count": len(results),
        "results": results,
        "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": "https://www.reddit.com/search/",
    }


def _giphy_api_key() -> str:
    _load_local_environment()
    api_key = os.environ.get("GIPHY_API_KEY", "").strip()
    if not api_key:
        raise ConfigurationError(
            "Der GIPHY-Zugang ist noch nicht eingerichtet. "
            "Bitte GIPHY_API_KEY in der lokalen .env-Datei ergänzen."
        )
    return api_key


def _fetch_brainrot_meme(query: str) -> dict[str, object]:
    now = time.time()
    cache_key = query.casefold()
    cached = _giphy_cache.get(cache_key)

    if cached and now - cached[0] < GIPHY_CACHE_SECONDS:
        results = cached[1]
    else:
        parameters = urlencode({
            "api_key": _giphy_api_key(),
            "q": query,
            "limit": 25,
            "rating": "pg-13",
            "lang": "en",
        })
        payload, _ = _request_bytes(f"{GIPHY_SEARCH_URL}?{parameters}")
        response = json.loads(payload.decode("utf-8"))
        results = []

        for item in response.get("data", []):
            if not isinstance(item, dict):
                continue
            images = item.get("images", {})
            if not isinstance(images, dict):
                continue
            rendition = images.get("downsized", {}) or images.get("fixed_height", {})
            image_url = rendition.get("url", "") if isinstance(rendition, dict) else ""
            if not image_url:
                continue
            results.append({
                "id": str(item.get("id") or ""),
                "title": str(item.get("title") or "Italian Brainrot Meme"),
                "imageUrl": str(image_url),
                "pageUrl": str(item.get("url") or "https://giphy.com/"),
            })

        _giphy_cache[cache_key] = (now, results)

    if not results:
        raise RuntimeError("GIPHY hat zu dieser Suche keine Memes gefunden.")

    return {
        "query": query,
        "result": random.choice(results),
        "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": "https://giphy.com/",
    }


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
        parsed_url = urlparse(self.path)
        if parsed_url.path == "/api/raceroom-leaderboard":
            self._serve_leaderboard()
            return
        if parsed_url.path == "/api/reddit-search":
            query = parse_qs(parsed_url.query).get("q", [""])[0].strip()
            self._serve_reddit_search(query)
            return
        if parsed_url.path == "/api/brainrot-meme":
            query = parse_qs(parsed_url.query).get("q", ["Italian Brainrot"])[0].strip()
            self._serve_brainrot_meme(query)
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

    def _serve_reddit_search(self, query: str) -> None:
        if len(query) < 2:
            self._send_json(400, {"error": "Bitte mindestens einen Suchbegriff eingeben."})
            return
        if len(query) > 240:
            self._send_json(400, {"error": "Die Reddit-Suchanfrage ist zu lang."})
            return

        try:
            self._send_json(200, _fetch_reddit_posts(query))
        except ConfigurationError as error:
            self._send_json(503, {"error": str(error), "configurationRequired": True})
        except HTTPError as error:
            status = 401 if error.code in {401, 403} else 502
            message = (
                "Reddit hat den App-Zugang abgelehnt. Bitte Client-ID, Secret und Freigabe prüfen."
                if status == 401
                else f"Reddit konnte nicht erreicht werden (HTTP {error.code})."
            )
            self._send_json(status, {"error": message})
        except (URLError, RuntimeError, ValueError, TypeError) as error:
            self._send_json(502, {"error": str(error)})

    def _serve_brainrot_meme(self, query: str) -> None:
        if len(query) < 2:
            self._send_json(400, {"error": "Bitte mindestens zwei Zeichen eingeben."})
            return
        if len(query) > 50:
            self._send_json(400, {"error": "Die GIPHY-Suchanfrage ist zu lang."})
            return

        try:
            self._send_json(200, _fetch_brainrot_meme(query))
        except ConfigurationError as error:
            self._send_json(503, {"error": str(error), "configurationRequired": True})
        except HTTPError as error:
            status = 401 if error.code in {401, 403} else 502
            message = (
                "GIPHY hat den API-Key abgelehnt. Bitte den Schlüssel prüfen."
                if status == 401
                else f"GIPHY konnte nicht erreicht werden (HTTP {error.code})."
            )
            self._send_json(status, {"error": message})
        except (URLError, RuntimeError, ValueError, TypeError) as error:
            self._send_json(502, {"error": str(error)})

    def _send_json(self, status: int, payload: object) -> None:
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
