"""The dashboard's HTTP front: a fixed set of static files and a JSON API, all behind the owner's Telegram launch data.

Only the demo, which holds no real account, sets `public` and answers anyone.

Caddy terminates TLS and forwards only the secret path prefix here, over a docker network with no internet route.
Anything outside the prefix, any unknown file and any unsigned API call gets a bare 404 or 401.
"""
from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import threading
import time
from urllib.parse import parse_qs, urlsplit

from macro_portfolio_dashboard.web import auth

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"
MAX_BODY = 8192
MAX_PARALLEL = 8
FAILS_ALLOWED, FAIL_WINDOW = 10, 600   # per client address: then 429 until the window passes
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".txt": "text/plain; charset=utf-8", ".svg": "image/svg+xml", ".woff2": "font/woff2"}
CSP = ("default-src 'none'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; frame-ancestors https://web.telegram.org https://*.telegram.org; base-uri 'none'; form-action 'none'")
HEADERS = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
           "Cross-Origin-Resource-Policy": "same-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
           "X-Robots-Tag": "noindex, nofollow"}


class Settings:
    def __init__(self, key: bytes, owner_id: int, prefix: str = "", public: bool = False):
        self.public = public
        self.key, self.owner_id = key, int(owner_id or 0)
        self.prefix = "/" + prefix.strip("/") if prefix.strip("/") else ""


def _files(static: Path) -> dict[str, tuple[bytes, str]]:
    """Every servable file, read once: requests never touch the filesystem."""
    result = {}
    for path in static.rglob("*"):
        if path.is_file() and path.suffix in TYPES:
            result[path.relative_to(static).as_posix()] = (path.read_bytes(), TYPES[path.suffix])
    return result


class _Throttle:
    def __init__(self):
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def blocked(self, who: str, now: float) -> bool:
        with self._lock:
            recent = [t for t in self._fails.get(who, []) if now - t < FAIL_WINDOW]
            self._fails[who] = recent
            return len(recent) >= FAILS_ALLOWED

    def fail(self, who: str, now: float) -> None:
        with self._lock:
            if len(self._fails) > 5000:
                self._fails.clear()
            self._fails.setdefault(who, []).append(now)


def _demo_page(page: bytes) -> bytes:
    """The page marked as the demo, without Telegram's script, which only a launch from Telegram needs."""
    lines = [line for line in page.splitlines(keepends=True) if b"telegram-web-app.js" not in line]
    return b"".join(lines).replace(b"<html ", b"<html data-demo ", 1)


def make_handler(api, settings: Settings, static: Path = STATIC):
    files = _files(static)
    if settings.public:
        page, kind = files["index.html"]
        files["index.html"] = _demo_page(page), kind
    slots = threading.BoundedSemaphore(MAX_PARALLEL)
    throttle = _Throttle()

    class Handler(BaseHTTPRequestHandler):
        server_version = "-"
        sys_version = ""
        timeout = 15   # a client that stalls mid-request loses its thread after this

        def log_message(self, fmt, *args):  # the default writes every request line to stderr
            pass

        def version_string(self):
            return "-"

        def _send(self, status, body: bytes = b"", kind: str = "text/plain; charset=utf-8", headers: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            for key, value in {**HEADERS, **(headers or {})}.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status, payload):
            body = json.dumps(payload, allow_nan=False, separators=(",", ":"), default=str).encode()
            self._send(status, body, "application/json", {"Cache-Control": "no-store"})

        def _client(self) -> str:
            forwarded = self.headers.get("X-Forwarded-For", "")
            return (forwarded.split(",")[-1].strip() or self.client_address[0])[:64]

        def _authorised(self, max_age: int) -> bool:
            if settings.public:
                return True
            who, now = self._client(), time.time()
            if throttle.blocked(who, now):
                self._json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "too many attempts"})
                return False
            header = self.headers.get("Authorization", "")
            try:
                if not header.startswith("tma "):
                    raise auth.Denied("missing")
                auth.check_init_data(header[4:], settings.key, settings.owner_id, max_age)
                return True
            except auth.Denied as exc:
                reason = str(exc)
            except Exception:
                reason = "malformed"
            if reason != "expired":
                throttle.fail(who, now)
                log.warning("Dashboard refused %s: %s", who, reason)
            self._json(HTTPStatus.UNAUTHORIZED, {"error": "expired" if reason == "expired" else "unauthorized"})
            return False

        def _route(self) -> str | None:
            """The path inside the prefix, or None for anything outside it."""
            path = urlsplit(self.path).path
            if not settings.prefix:
                return path
            return path[len(settings.prefix):] if path.startswith(settings.prefix + "/") else None

        def _guard(self, fn):
            if not slots.acquire(blocking=False):
                return self._send(HTTPStatus.SERVICE_UNAVAILABLE, b"busy")
            try:
                fn()
            except Exception:
                log.exception("Dashboard request failed")
                try:
                    self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "server error"})
                except Exception:
                    pass
            finally:
                slots.release()

        def do_HEAD(self):
            self._guard(self._get)

        def do_GET(self):
            self._guard(self._get)

        def do_POST(self):
            self._guard(self._post)

        def _refuse(self):
            self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"", headers={"Allow": "GET, HEAD, POST"})

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = _refuse

        def _get(self):
            if urlsplit(self.path).path == "/health":
                return self._send(HTTPStatus.OK, b"ok")
            if settings.prefix and urlsplit(self.path).path == settings.prefix:
                return self._send(HTTPStatus.MOVED_PERMANENTLY, headers={"Location": settings.prefix + "/"})
            path = self._route()
            if path is None:
                return self._send(HTTPStatus.NOT_FOUND)
            if path.startswith("/api/"):
                if not self._authorised(auth.READ_AGE):
                    return
                query = parse_qs(urlsplit(self.path).query, max_num_fields=20)
                result = api.get(path[5:], {k: v[0][:200] for k, v in query.items()})
                if result is None:
                    return self._json(HTTPStatus.NOT_FOUND, {"error": "unknown view"})
                return self._json(HTTPStatus.OK, result)
            name = "index.html" if path == "/" else path.removeprefix("/static/") if path.startswith("/static/") else None
            found = files.get(name) if name else None
            if found is None:
                return self._send(HTTPStatus.NOT_FOUND)
            body, kind = found
            self._send(HTTPStatus.OK, body, kind, {"Cache-Control": "no-cache" if name == "index.html" else "private, max-age=300"})

        def _post(self):
            path = self._route()
            if path is None or not path.startswith("/api/"):
                return self._send(HTTPStatus.NOT_FOUND)
            if not self._authorised(auth.WRITE_AGE):
                return
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                return self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "JSON only"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 < length <= MAX_BODY:
                return self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "body"})
            try:
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json(HTTPStatus.BAD_REQUEST, {"error": "JSON object expected"})
            try:
                result = api.post(path[5:], body)
            except ValueError as exc:
                return self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)[:300]})
            if result is None:
                return self._json(HTTPStatus.NOT_FOUND, {"error": "unknown action"})
            return self._json(HTTPStatus.OK, result)

    return Handler


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16


def serve(api, settings: Settings, host: str = "0.0.0.0", port: int = 8080, background: bool = False) -> ThreadingHTTPServer:
    httpd = _Server((host, port), make_handler(api, settings))
    log.info("Dashboard listening on %s:%d", host, port)
    if background:
        threading.Thread(target=httpd.serve_forever, name="dashboard", daemon=True).start()
    else:
        httpd.serve_forever()
    return httpd
