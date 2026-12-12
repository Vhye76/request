import json
import logging
import os
import sys
import threading
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import VERSION
from . import auth as authmod, store as storemod, tls as tlsmod, tmdb
from .settings import SettingsError

log = logging.getLogger("webui")

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
HTML = "text/html; charset=utf-8"
SVG = "image/svg+xml"
POSTER_CACHE_CONTROL = "public, max-age=604800, immutable"
REQUEST_PAGES = {"/": "index.html"}
ADMIN_PAGES = {
    "/admin": "admin.html",
    "/admin/settings": "settings.html",
    "/admin/account": "account.html",
}
SHARED_ASSETS = {
    "/static/common.js": ("common.js", "text/javascript; charset=utf-8"),
    "/static/common.css": ("common.css", "text/css; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", SVG),
    "/favicon.ico": ("favicon.svg", SVG),
}
#----- the caller while authentication is off:  every gate passes, no account endpoint applies.
OPERATOR = {"id": None, "username": None}
REQUESTS_CLOSED = "requests are not open yet"
IN_LIBRARY = "already in the library"
TMDB_DOWN = "TMDb could not be reached, try again shortly"

HANDSHAKE_TIMEOUT = 10
REQUEST_TIMEOUT = 60
MAX_BODY_BYTES = 64 * 1024


#----- The listener
class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, handler, context):
        self.context = context
        super().__init__(address, handler)

    #----- wrapped without a handshake, so a silent client cannot stall the accept loop.
    def get_request(self):
        connection, address = self.socket.accept()
        wrapped = self.context.wrap_socket(connection, server_side=True, do_handshake_on_connect=False)
        return wrapped, address

    def handle_error(self, request, client_address):
        log.debug("connection from %s dropped: %s", client_address[0], sys.exc_info()[1])


#----- Request handling
class Handler(BaseHTTPRequestHandler):
    server_version = "request"
    timeout = REQUEST_TIMEOUT

    #----- the handshake runs here, in the request thread, under its own timeout.
    def setup(self):
        self.request.settimeout(HANDSHAKE_TIMEOUT)
        self.request.do_handshake()
        super().setup()

    @property
    def app(self):
        return self.server.app

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    def _send(self, status, body, content_type="application/json", cache="no-store", headers=None):
        payload = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in (headers or ()):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, status, data, headers=None):
        self._send(status, json.dumps(data, default=str, separators=(",", ":")), headers=headers)

    def _static(self, name, content_type, cache="no-store"):
        target = os.path.join(STATIC, name)
        if not os.path.isfile(target):
            return self._json(404, {"error": "missing static asset"})
        with open(target, "rb") as fh:
            return self._send(200, fh.read(), content_type, cache=cache)

    #----- The session gate
    def _cookie_token(self):
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except CookieError:
            return None
        morsel = jar.get(authmod.COOKIE)
        return morsel.value if morsel else None

    def _user(self):
        auth = self.app.auth
        if not auth.enabled:
            return OPERATOR
        return auth.session_user(self._cookie_token())

    def _address(self):
        return self.client_address[0] if self.client_address else ""

    def _set_cookie(self, token):
        return [("Set-Cookie", "%s=%s; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=%d"
                 % (authmod.COOKIE, token, self.app.auth.session_hours() * 3600))]

    def _clear_cookie(self):
        return [("Set-Cookie", "%s=; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0" % authmod.COOKIE)]

    def _login_required(self):
        return self._json(401, {"error": "login required"})

    def _provider_failure(self, exc):
        if isinstance(exc, tmdb.NotFound):
            return self._json(404, {"error": "TMDb has no such title"})
        log.warning("TMDb call failed: %s", exc)
        return self._json(502, {"error": TMDB_DOWN})

    #----- Routes
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        try:
            if path == "/api/health":
                return self._json(200, {"ok": True, "version": VERSION})
            if path in SHARED_ASSETS:
                name, content_type = SHARED_ASSETS[path]
                return self._static(name, content_type, cache="max-age=86400" if content_type == SVG else "no-store")
            if path in REQUEST_PAGES:
                return self._static(REQUEST_PAGES[path], HTML)
            if path == "/api/open":
                return self._json(200, {"open": self.app.settings.tmdb_key_set()})
            if path == "/api/search":
                return self._search(parse_qs(parsed.query).get("q", [""])[0])
            if path.startswith("/api/title/"):
                parts = path.split("/")
                if len(parts) != 5:
                    return self._json(404, {"error": "not found"})
                return self._title(parts[3], parts[4])
            if path.startswith("/api/poster/"):
                found = self.app.client.poster(path.rsplit("/", 1)[1])
                if found is None:
                    return self._json(404, {"error": "no poster"})
                data, content_type = found
                return self._send(200, data, content_type, POSTER_CACHE_CONTROL)
            if path == "/api/login":
                return self._json(200, self.app.login_state())
            #----- everything above is open;  everything below passes the session gate.
            user = self._user()
            if path in ADMIN_PAGES:
                if user is None:
                    return self._static("login.html", HTML)
                return self._static(ADMIN_PAGES[path], HTML)
            if not path.startswith("/api/"):
                return self._json(404, {"error": "not found"})
            if user is None:
                return self._login_required()
            if path == "/api/status":
                return self._json(200, self.app.status(user))
            if path == "/api/settings":
                return self._json(200, self.app.settings.describe())
            if path == "/api/account":
                return self._json(200, self.app.auth.account_view(user))
            if path == "/api/admin/requests":
                status = parse_qs(parsed.query).get("status", ["open"])[0]
                if status not in ("open", "done", "all"):
                    return self._json(400, {"error": "status must be open, done or all"})
                return self._json(200, self.app.requests_view(status))
        except ValueError as exc:
            return self._json(400, {"error": str(exc) or "bad request"})
        except Exception as exc:
            log.exception("GET %s failed", path)
            return self._json(500, {"error": str(exc)})
        return self._json(404, {"error": "not found"})

    #----- The request page
    def _search(self, query):
        if not self.app.settings.tmdb_key_set():
            return self._json(409, {"error": REQUESTS_CLOSED})
        try:
            results = self.app.client.search(query)
        except tmdb.ProviderError as exc:
            return self._provider_failure(exc)
        for row in results:
            row["in_library"] = self.app.library.holds(row["kind"], row["tmdb_id"])
        return self._json(200, {"results": results})

    def _title(self, kind, tmdb_id):
        if not self.app.settings.tmdb_key_set():
            return self._json(409, {"error": REQUESTS_CLOSED})
        if kind not in tmdb.KINDS or not tmdb_id.isdigit():
            return self._json(404, {"error": "not found"})
        try:
            card = self.app.client.details(kind, int(tmdb_id))
        except tmdb.ProviderError as exc:
            return self._provider_failure(exc)
        card.pop("poster_path", None)
        card["in_library"] = self.app.library.holds(kind, card["tmdb_id"], card.get("tvdb_id"))
        card.pop("tvdb_id", None)
        return self._json(200, card)

    def do_POST(self):
        path = urlparse(self.path).path.rstrip("/")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return self._json(400, {"error": "body must be a JSON object"})
        #----- refused unread, since the body is read before the session gate.
        if length < 0 or length > MAX_BODY_BYTES:
            return self._json(413, {"error": "body is larger than %d bytes" % MAX_BODY_BYTES})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("not an object")
        except (TypeError, ValueError):
            return self._json(400, {"error": "body must be a JSON object"})
        try:
            return self._post(path, body)
        except authmod.AuthRefused as exc:
            return self._json(exc.status, {"error": str(exc)})
        except Exception as exc:
            log.exception("POST %s failed", path)
            return self._json(500, {"error": str(exc)})

    def _post(self, path, body):
        if path == "/api/request":
            return self._request(body)
        if path.startswith("/api/setup") or path == "/api/login":
            return self._entry(path, body)
        user = self._user()
        if user is None:
            return self._login_required()
        if path == "/api/logout":
            self.app.auth.logout(self._cookie_token())
            return self._json(200, {"ok": True}, headers=self._clear_cookie())
        if path.startswith("/api/account") or path.startswith("/api/users"):
            return self._account(path, body, user)
        if path == "/api/settings":
            try:
                return self._json(200, self.app.change_settings(body, user))
            except SettingsError as exc:
                return self._json(400, {"errors": exc.errors})
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
        m = path.split("/")
        if len(m) == 6 and m[1] == "api" and m[2] == "admin" and m[3] == "requests" and m[5] in ("done", "reopen"):
            try:
                request_id = int(m[4])
            except ValueError:
                return self._json(400, {"error": "bad request id"})
            try:
                row = self.app.set_status(request_id, m[5], user)
            except storemod.Conflict as exc:
                return self._json(409, {"error": str(exc)})
            if row is None:
                return self._json(404, {"error": "no such request"})
            return self._json(200, {"ok": True, "request": row})
        return self._json(404, {"error": "not found"})

    def _request(self, body):
        if not self.app.settings.tmdb_key_set():
            return self._json(409, {"error": REQUESTS_CLOSED})
        kind = body.get("kind")
        tmdb_id = body.get("tmdb_id")
        if kind not in tmdb.KINDS:
            return self._json(400, {"error": "kind must be movie or tv"})
        if isinstance(tmdb_id, bool) or not isinstance(tmdb_id, int) or tmdb_id <= 0:
            return self._json(400, {"error": "tmdb_id must be a positive whole number"})
        #----- the stored snapshot comes from TMDb, never from the posted body.
        try:
            card = self.app.client.details(kind, tmdb_id)
        except tmdb.ProviderError as exc:
            return self._provider_failure(exc)
        if self.app.library.holds(kind, tmdb_id, card.get("tvdb_id")):
            return self._json(409, {"error": IN_LIBRARY, "in_library": True})
        self.app.open_request(card, self._address())
        return self._json(200, {"ok": True, "requested": True})

    #----- First run and login
    def _entry(self, path, body):
        auth = self.app.auth
        address = self._address()
        if path == "/api/setup/totp":
            if not auth.first_run():
                raise authmod.AuthRefused("the first account already exists", 409)
            username = authmod.check_username(body.get("username"))
            return self._json(200, authmod.enrollment(username))
        if path == "/api/setup":
            token = auth.setup(body, address)
            if token is None:
                return self._json(200, {"ok": True, "enabled": False})
            return self._json(200, {"ok": True, "enabled": True}, headers=self._set_cookie(token))
        if path == "/api/login":
            if not auth.enabled:
                return self._json(409, {"error": "authentication is disabled"})
            try:
                token = auth.login(body.get("username"), body.get("password"), body.get("code"), address)
            except authmod.LockedOut as exc:
                return self._json(429, {"error": str(exc), "retry_after": exc.retry_after},
                                  headers=[("Retry-After", str(exc.retry_after))])
            except authmod.AuthError as exc:
                return self._json(401, {"error": str(exc)})
            return self._json(200, {"ok": True}, headers=self._set_cookie(token))
        return self._json(404, {"error": "not found"})

    #----- Account and user management
    def _account(self, path, body, user):
        auth = self.app.auth
        #----- reachable while authentication is off, since turning it on happens here.
        if path == "/api/account/auth":
            changed = auth.set_enabled(user, body.get("enabled"), body.get("password"), body.get("code"),
                                       self._address())
            return self._json(200, {"ok": True, "changed": changed, "enabled": auth.enabled})
        if not auth.enabled or user.get("id") is None:
            return self._json(409, {"error": "authentication is disabled"})
        if path == "/api/account/password":
            auth.change_password(user, body.get("current"), body.get("new"), body.get("code"))
            return self._json(200, {"ok": True, "action": "password changed, other sessions signed out"})
        if path == "/api/account/totp/enroll":
            return self._json(200, auth.enroll_totp(user))
        if path == "/api/account/totp/confirm":
            auth.confirm_totp(user, body.get("code"))
            return self._json(200, {"ok": True, "action": "authenticator confirmed"})
        if path == "/api/account/totp/disable":
            auth.disable_totp(user, body.get("password"), body.get("code"))
            return self._json(200, {"ok": True, "action": "authenticator removed"})
        if path == "/api/account/mode":
            changed = auth.set_mode(user, body.get("mode"), body.get("password"), body.get("code"))
            return self._json(200, {"ok": True, "changed": changed})
        if path == "/api/users":
            auth.add_user(user, body.get("username"), body.get("password"))
            return self._json(200, {"ok": True, "action": "user added"})
        m = path.split("/")
        if len(m) == 5 and m[1] == "api" and m[2] == "users" and m[4] == "delete":
            auth.remove_user(user, m[3])
            return self._json(200, {"ok": True, "action": "user removed"})
        return self._json(404, {"error": "not found"})


#----- The server
def _public_request(row):
    out = dict(row)
    out["poster"] = tmdb.poster_file(out.pop("poster_path", None))
    out["tmdb_url"] = "https://www.themoviedb.org/%s/%d" % (row["kind"], row["tmdb_id"])
    return out


class WebUI:
    def __init__(self, cfg, store, settings, auth, client, library, tls_pair):
        self.cfg = cfg
        self.store = store
        self.settings = settings
        self.auth = auth
        self.client = client
        self.library = library
        self.tls_pair = tls_pair
        self.httpd = None
        self.thread = None

    def login_state(self):
        return {"enabled": self.auth.enabled, "setup": self.auth.first_run()}

    def status(self, user=None):
        return {
            "version": VERSION,
            "auth": {"enabled": self.auth.enabled, "user": (user or {}).get("username")},
            "tmdb_key_set": self.settings.tmdb_key_set(),
            "counts": self.store.request_counts(),
        }

    def requests_view(self, status):
        rows = self.store.requests(None if status == "all" else status)
        return {"requests": [_public_request(r) for r in rows], "counts": self.store.request_counts()}

    def open_request(self, card, address):
        row, created = self.store.request_open(
            card["kind"], card["tmdb_id"], card["title"], card["year"], card["overview"], card["poster_path"],
        )
        label = "%s %s (%s)" % (card["kind"], card["title"], card["year"] or "no year")
        if created:
            log.info("request %d opened for %s tmdb %d from %s", row["id"], label, card["tmdb_id"], address)
        else:
            log.info("request %d already open for %s, asked again from %s", row["id"], label, address)
        return row

    def set_status(self, request_id, action, user):
        actor = (user or {}).get("username") or "operator"
        status = storemod.DONE if action == "done" else storemod.OPEN
        row = self.store.request_set_status(request_id, status)
        if row is not None:
            log.info("request %d %s %s (%s) marked %s by %s", request_id, row["kind"], row["title"],
                     row["year"] or "no year", status, actor)
            row = _public_request(row)
        return row

    def change_settings(self, body, user=None):
        actor = (user or {}).get("username") or "operator"
        changed = []
        if body.get("reset"):
            if not isinstance(body["reset"], list):
                raise ValueError("reset must be a list of keys")
            changed += self.settings.reset(body["reset"])
        if body.get("set"):
            if not isinstance(body["set"], dict):
                raise ValueError("set must be an object of key to value")
            changed += self.settings.update(body["set"])
        if not body.get("reset") and not body.get("set"):
            raise ValueError("nothing to change, pass set or reset")
        for key, old, new in changed:
            log.info("setting %s changed %s -> %s by %s", key,
                     self.settings.display(key, old), self.settings.display(key, new), actor)
        view = self.settings.describe()
        view["changed"] = [k for k, _o, _n in changed]
        return view

    def start(self):
        context = tlsmod.load(*self.tls_pair)
        self.httpd = Server(("0.0.0.0", self.cfg.web_port), Handler, context)
        self.httpd.app = self
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="webui", daemon=True)
        self.thread.start()
        log.info("web UI listening on https://0.0.0.0:%d", self.cfg.web_port)

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
