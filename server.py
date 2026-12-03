"""Lokaler Entwicklungsserver mit API-Proxys für das Dashboard.

Start: python server.py
Aufruf: http://127.0.0.1:8000/index_erweitert.html
"""

from __future__ import annotations

import base64
from datetime import date
from email.parser import BytesParser
from email.policy import default as email_policy
import json
import os
import random
import re
import secrets
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen


HOST = "127.0.0.1"
PORT = int(os.environ.get("DASHBOARD_PORT", "8000"))
RACEROOM_ORIGIN = "https://game.raceroomracing.com"
RANKINGS_PAGE = f"{RACEROOM_ORIGIN}/multiplayer-rankings"
CACHE_SECONDS = 60
REDDIT_TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
REDDIT_SEARCH_URL = "https://oauth.reddit.com/search"
REDDIT_MAX_RESULTS = 100
GIPHY_SEARCH_URL = "https://api.giphy.com/v1/gifs/search"
GIPHY_CACHE_SECONDS = 600
WEBHOOK_RESPONSE_MAX_BYTES = 32 * 1024
FORM_MAX_REQUEST_BYTES = 6 * 1024 * 1024
FORM_MAX_FILE_BYTES = 5 * 1024 * 1024
FORM_TOKEN_TTL_SECONDS = 30 * 60
FORM_MIN_FILL_SECONDS = 3
FORM_RATE_LIMIT_WINDOW_SECONDS = 10 * 60
FORM_RATE_LIMIT_MAX_REQUESTS = 8

_client_config: dict[str, str | int] | None = None
_leaderboard_cache: tuple[float, dict[str, object]] | None = None
_reddit_token_cache: tuple[float, str] | None = None
_giphy_cache: dict[str, tuple[float, list[dict[str, str]]]] = {}
_form_tokens: dict[str, tuple[float, str]] = {}
_form_attempts: dict[str, list[float]] = {}
_form_security_lock = threading.Lock()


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


def _application_webhook_url() -> str:
    """Lädt und begrenzt das Ziel, damit Konfiguration nicht zu SSRF führen kann."""
    _load_local_environment()
    endpoint = os.environ.get("APPLICATION_WEBHOOK_URL", "").strip()
    parsed = urlparse(endpoint)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "webhook.site"
        or not re.fullmatch(r"/[0-9a-fA-F-]{36}", parsed.path)
        or parsed.query
        or parsed.fragment
    ):
        raise ConfigurationError(
            "Der Bewerbungs-Webhook ist nicht eingerichtet. "
            "Bitte APPLICATION_WEBHOOK_URL in der lokalen .env ergänzen."
        )
    return endpoint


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


def _clean_form_value(value: str, max_length: int) -> str:
    """Entfernt Steuerzeichen und begrenzt Eingaben vor jeder weiteren Verarbeitung."""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value).strip()
    return cleaned[:max_length]


def _validate_application(
    fields: dict[str, str],
    files: dict[str, tuple[str, str, bytes]],
) -> dict[str, str]:
    errors: dict[str, str] = {}
    allowed_fields = {
        "gender", "first_name", "last_name", "street", "postal_code", "city",
        "email", "phone", "contact_method", "birth_date", "motivation",
        "portfolio_url", "privacy_accepted", "company_website", "csrf_token",
    }
    unexpected = set(fields) - allowed_fields
    if unexpected:
        errors["form"] = "Das Formular enthält nicht erlaubte Felder."

    gender = _clean_form_value(fields.get("gender", ""), 20)
    if gender not in {"frau", "mann", "divers", "keine_angabe"}:
        errors["gender"] = "Ungültige Auswahl."

    for field_name, label in (("first_name", "Vorname"), ("last_name", "Name")):
        value = _clean_form_value(fields.get(field_name, ""), 80)
        if not re.fullmatch(r"[^\d<>{}\[\]\\]{2,80}", value):
            errors[field_name] = f"{label} ist ungültig."

    street = _clean_form_value(fields.get("street", ""), 120)
    if len(street) < 3:
        errors["street"] = "Strasse und Hausnummer fehlen."

    if not re.fullmatch(r"\d{4}", fields.get("postal_code", "").strip()):
        errors["postal_code"] = "Die PLZ muss aus vier Ziffern bestehen."

    city = _clean_form_value(fields.get("city", ""), 80)
    if len(city) < 2 or any(character in city for character in "<>{}[]"):
        errors["city"] = "Der Ort ist ungültig."

    email = _clean_form_value(fields.get("email", ""), 254)
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        errors["email"] = "Die E-Mail-Adresse ist ungültig."

    phone = _clean_form_value(fields.get("phone", ""), 24)
    if not re.fullmatch(r"[+0-9 ()/\-]{8,24}", phone):
        errors["phone"] = "Die Handy-Nummer ist ungültig."

    if fields.get("contact_method", "") not in {"email", "phone"}:
        errors["contact_method"] = "Ungültiger Kontaktweg."

    try:
        birth_date = date.fromisoformat(fields.get("birth_date", ""))
        if birth_date < date(1900, 1, 1) or birth_date > date.today():
            raise ValueError
    except ValueError:
        errors["birth_date"] = "Das Geburtsdatum ist ungültig."

    motivation = _clean_form_value(fields.get("motivation", ""), 3001)
    if not 120 <= len(motivation) <= 3000:
        errors["motivation"] = "Das Motivationsschreiben muss 120 bis 3000 Zeichen enthalten."

    portfolio_url = _clean_form_value(fields.get("portfolio_url", ""), 500)
    if portfolio_url:
        parsed_portfolio = urlparse(portfolio_url)
        if parsed_portfolio.scheme not in {"http", "https"} or not parsed_portfolio.netloc:
            errors["portfolio_url"] = "Der Portfolio-Link ist ungültig."

    if fields.get("privacy_accepted", "") != "accepted":
        errors["privacy_accepted"] = "Die Datenschutzbestimmungen müssen akzeptiert werden."

    resume = files.get("resume")
    if not resume:
        errors["resume"] = "Der Lebenslauf fehlt."
    else:
        filename, content_type, content = resume
        if (
            not filename.lower().endswith(".pdf")
            or content_type not in {"application/pdf", "application/octet-stream"}
            or not content.startswith(b"%PDF-")
            or not 1 <= len(content) <= FORM_MAX_FILE_BYTES
        ):
            errors["resume"] = "Der Lebenslauf muss eine gültige PDF-Datei bis 5 MB sein."

    unexpected_files = set(files) - {"resume"}
    if unexpected_files:
        errors["files"] = "Nicht erlaubter Datei-Upload."

    return errors


def _multipart_value(name: str, value: str, boundary: str) -> bytes:
    safe_name = re.sub(r"[^A-Za-z0-9_]", "", name)
    return (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{safe_name}"\r\n'
        "Content-Type: text/plain; charset=utf-8\r\n\r\n"
    ).encode("ascii") + value.encode("utf-8") + b"\r\n"


def _forward_application_to_webhook(
    fields: dict[str, str],
    resume: tuple[str, str, bytes],
) -> dict[str, object]:
    endpoint = _application_webhook_url()
    boundary = f"----DashboardForm{secrets.token_hex(16)}"
    submission_id = f"application-{secrets.token_hex(8)}"
    allowed_forward_fields = (
        "gender", "first_name", "last_name", "street", "postal_code", "city",
        "email", "phone", "contact_method", "birth_date", "motivation",
        "portfolio_url", "privacy_accepted",
    )
    parts = [
        _multipart_value("submission_id", submission_id, boundary),
        _multipart_value("received_at", time.strftime("%Y-%m-%dT%H:%M:%S%z"), boundary),
    ]
    for field_name in allowed_forward_fields:
        parts.append(_multipart_value(
            field_name,
            _clean_form_value(fields.get(field_name, ""), 3000),
            boundary,
        ))

    filename, _, pdf_content = resume
    safe_filename = re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename).name)[:120] or "lebenslauf.pdf"
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="resume"; filename="{safe_filename}"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode("ascii")
        + pdf_content
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("ascii"))
    body = b"".join(parts)

    request = Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json, text/plain, text/html, application/xml",
            "User-Agent": "Dashboard-Application-Form/1.0",
        },
        method="POST",
    )
    with urlopen(request, timeout=20) as response:
        response_body = response.read(WEBHOOK_RESPONSE_MAX_BYTES + 1)
        truncated = len(response_body) > WEBHOOK_RESPONSE_MAX_BYTES
        response_body = response_body[:WEBHOOK_RESPONSE_MAX_BYTES]
        content_type = response.headers.get_content_type()
        charset = response.headers.get_content_charset() or "utf-8"
        if content_type.startswith("text/") or content_type in {
            "application/json", "application/xml", "application/xhtml+xml"
        }:
            preview = response_body.decode(charset, errors="replace")
        else:
            preview = f"Binäre Antwort: {len(response_body)} Bytes"
        if truncated:
            preview += "\n… Antwort für die Anzeige gekürzt."
        return {
            "submissionId": submission_id,
            "status": int(response.status),
            "contentType": content_type,
            "bodyPreview": preview,
        }


class DashboardHandler(SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        # Entwicklungsdateien nie im Browser-Cache festhalten. Dadurch werden
        # Änderungen an CSS und JavaScript nach einem normalen Reload sichtbar.
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        super().end_headers()

    def do_GET(self) -> None:
        parsed_url = urlparse(self.path)
        if parsed_url.path in {"/", "/home"}:
            self.path = "/index_erweitert.html"
            super().do_GET()
            return
        if parsed_url.path in {"/formular", "/formular/"}:
            self.path = "/formular.html"
            super().do_GET()
            return
        if parsed_url.path == "/api/application-form-config":
            self._serve_application_form_config()
            return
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

    def do_POST(self) -> None:
        parsed_url = urlparse(self.path)
        if parsed_url.path == "/api/applications":
            self._receive_application()
            return
        self._send_json(404, {"error": "Dieser Endpoint existiert nicht."})

    def _client_key(self) -> str:
        return str(self.client_address[0])

    def _is_same_origin_request(self) -> bool:
        expected_host = self.headers.get("Host", "").lower()
        origin = self.headers.get("Origin", "")
        referer = self.headers.get("Referer", "")
        source = origin or referer
        if not expected_host or not source:
            return False
        try:
            return urlparse(source).netloc.lower() == expected_host
        except ValueError:
            return False

    def _serve_application_form_config(self) -> None:
        token = secrets.token_urlsafe(32)
        now = time.time()
        client_key = self._client_key()
        with _form_security_lock:
            expired = [
                stored_token
                for stored_token, (created_at, _) in _form_tokens.items()
                if now - created_at > FORM_TOKEN_TTL_SECONDS
            ]
            for stored_token in expired:
                _form_tokens.pop(stored_token, None)
            _form_tokens[token] = (now, client_key)
        self._send_json(200, {
            "csrfToken": token,
            "expiresIn": FORM_TOKEN_TTL_SECONDS,
            "maxPdfBytes": FORM_MAX_FILE_BYTES,
        })

    def _read_multipart_form(self) -> tuple[dict[str, str], dict[str, tuple[str, str, bytes]]]:
        content_type = self.headers.get("Content-Type", "")
        if not content_type.lower().startswith("multipart/form-data;"):
            raise ValueError("Das Formular muss als multipart/form-data gesendet werden.")

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise ValueError("Ungültige Anfragegrösse.") from error
        if not 1 <= content_length <= FORM_MAX_REQUEST_BYTES:
            raise ValueError("Die Anfrage ist leer oder grösser als 6 MB.")

        body = self.rfile.read(content_length)
        message = BytesParser(policy=email_policy).parsebytes(
            b"Content-Type: " + content_type.encode("ascii", errors="ignore")
            + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
        )
        if not message.is_multipart():
            raise ValueError("Die Formulardaten konnten nicht gelesen werden.")

        fields: dict[str, str] = {}
        files: dict[str, tuple[str, str, bytes]] = {}
        for part in message.iter_parts():
            field_name = part.get_param("name", header="content-disposition")
            if not field_name or field_name in fields or field_name in files:
                raise ValueError("Doppelte oder ungültige Formularfelder sind nicht erlaubt.")

            payload = part.get_payload(decode=True) or b""
            filename = part.get_filename()
            if filename is not None:
                files[field_name] = (
                    Path(filename).name[:180],
                    part.get_content_type().lower(),
                    payload,
                )
                continue

            charset = part.get_content_charset() or "utf-8"
            fields[field_name] = payload.decode(charset, errors="replace")
        return fields, files

    def _receive_application(self) -> None:
        if not self._is_same_origin_request():
            self._send_json(403, {"error": "Die Anfrage stammt nicht von diesem Formular."})
            return

        now = time.time()
        client_key = self._client_key()
        with _form_security_lock:
            recent_attempts = [
                attempt for attempt in _form_attempts.get(client_key, [])
                if now - attempt < FORM_RATE_LIMIT_WINDOW_SECONDS
            ]
            if len(recent_attempts) >= FORM_RATE_LIMIT_MAX_REQUESTS:
                self._send_json(429, {"error": "Zu viele Versuche. Bitte in zehn Minuten erneut versuchen."})
                return
            recent_attempts.append(now)
            _form_attempts[client_key] = recent_attempts

        try:
            fields, files = self._read_multipart_form()
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
            return

        # Honeypot: Das unsichtbare Feld wird von normalen Nutzerinnen und Nutzern nie ausgefüllt.
        if fields.get("company_website", "").strip():
            self._send_json(400, {"error": "Die Anfrage wurde als automatisiert erkannt."})
            return

        token = fields.get("csrf_token", "").strip()
        with _form_security_lock:
            token_data = _form_tokens.pop(token, None)
        if not token_data:
            self._send_json(403, {"error": "Der Sicherheits-Token fehlt oder wurde bereits verwendet."})
            return

        token_created_at, token_client = token_data
        token_age = now - token_created_at
        if token_client != client_key or token_age > FORM_TOKEN_TTL_SECONDS:
            self._send_json(403, {"error": "Der Sicherheits-Token ist ungültig oder abgelaufen."})
            return
        if token_age < FORM_MIN_FILL_SECONDS:
            self._send_json(400, {"error": "Das Formular wurde ungewöhnlich schnell versendet. Bitte erneut versuchen."})
            return

        errors = _validate_application(fields, files)
        if errors:
            self._send_json(422, {
                "error": "Einige Angaben sind ungültig. Bitte das Formular prüfen.",
                "fields": errors,
            })
            return

        try:
            webhook_response = _forward_application_to_webhook(fields, files["resume"])
        except ConfigurationError as error:
            self._send_json(503, {"error": str(error), "configurationRequired": True})
            return
        except HTTPError as error:
            self._send_json(502, {
                "error": f"Webhook.site hat die Bewerbung abgelehnt (HTTP {error.code})."
            })
            return
        except (URLError, TimeoutError, RuntimeError, ValueError, TypeError) as error:
            self._send_json(502, {
                "error": f"Webhook.site konnte nicht erreicht werden: {error}"
            })
            return

        self._send_json(200, {
            "message": "Die Bewerbung wurde geprüft und erfolgreich an Webhook.site übermittelt.",
            "submissionId": webhook_response["submissionId"],
            "webhookResponse": webhook_response,
        })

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
    print(f"Dashboard läuft unter http://{HOST}:{PORT}/")
    print(f"Bewerbungsformular: http://{HOST}:{PORT}/formular")
    ThreadingHTTPServer((HOST, PORT), handler).serve_forever()
