"""Application factory for the wiki."""

from __future__ import annotations

import importlib
import json
import logging
import os
import pkgutil
import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from flask import (
    Flask,
    Response,
    abort,
    g,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask.sessions import SecureCookieSession, SecureCookieSessionInterface
from flask.wrappers import Request
from itsdangerous import BadSignature
from werkzeug.exceptions import BadRequest, HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from .. import __version__
from ..core import downloads, logformat, web
from ..core.assets import SharedAssetsFlask
from ..core.i18n import Catalog
from ..core.json import SafeJSONProvider
from ..core.ratelimit import MemoryLimiter
from ..core.sqlite import Database, DatabaseUnavailable, is_unavailable
from . import auth, i18n, migrations, registry, settings
from .config import PACKAGE_ROOT, Config, load_config
from .db import close_request_session, connection_scope

log = logging.getLogger("bananawiki")

GLOBAL_RATE_LIMIT = 300  # requests per minute per client, per worker
MAX_JSON_BYTES = 2 * 1024 * 1024
HOST_COOKIE_PREFIX = "__Host-"
# In the instance folder: when this wiki first started with prefixed session cookies.
HOST_COOKIE_MARKER = ".host_cookie_since"


class _SessionInterface(SecureCookieSessionInterface):
    """Signed-cookie sessions (compatible with 1.4 cookies).

    ``Secure`` follows the actual request scheme unless ``BW_SECURE_COOKIES``
    forces it; "remember me" sessions last longer than ordinary ones.

    A secure cookie is named ``__Host-<name>``. Hosted wikis are sibling
    subdomains and a wiki controls its own responses (its admins may run
    plugins), so it could set ``<name>`` for the parent domain and sign a
    visitor of another wiki in as someone else. Browsers refuse a ``__Host-``
    cookie with a Domain or a path other than ``/``. Plain HTTP keeps the
    plain name (desktop app, local use).

    Over HTTPS a plain-name session is read once, when the prefixed one is
    missing, and moved to the prefixed name, so an upgrade signs nobody out.
    Only a cookie signed before this version first started (*legacy_before*)
    moves: after that the wiki never issues one over HTTPS, so a newer one
    can only have been planted.
    """

    def __init__(self, legacy_before: float = 0.0):
        self.legacy_before = legacy_before

    def get_cookie_secure(self, app: Flask) -> bool:
        forced = app.config["BW"].secure_cookies
        if forced is not None:
            return forced
        try:
            return request.is_secure
        except RuntimeError:
            return False

    def get_cookie_name(self, app: Flask) -> str:
        name = app.config["SESSION_COOKIE_NAME"]
        return HOST_COOKIE_PREFIX + name if self.get_cookie_secure(app) else name

    def get_cookie_domain(self, app: Flask) -> str | None:
        return None if self.get_cookie_secure(app) else super().get_cookie_domain(app)

    def get_cookie_path(self, app: Flask) -> str:
        return "/" if self.get_cookie_secure(app) else super().get_cookie_path(app)

    def open_session(self, app: Flask, request: Request) -> SecureCookieSession | None:
        plain = app.config["SESSION_COOKIE_NAME"]
        if not self.get_cookie_secure(app) or self.get_cookie_name(app) in request.cookies:
            return super().open_session(app, request)
        serializer = self.get_signing_serializer(app)
        legacy = request.cookies.getlist(plain)
        if serializer is None or len(legacy) != 1:  # none, or one planted beside the real one
            return super().open_session(app, request)
        max_age = int(app.permanent_session_lifetime.total_seconds())
        try:
            data, signed_at = serializer.loads(legacy[0], max_age=max_age, return_timestamp=True)
        except BadSignature:
            return self.session_class()
        if signed_at.timestamp() >= self.legacy_before:
            return self.session_class()
        session_obj = self.session_class(data)
        session_obj.modified = True  # re-issued under the prefixed name
        return session_obj

    def save_session(self, app: Flask, session_obj: Any, response: Response) -> None:
        super().save_session(app, session_obj, response)
        plain = app.config["SESSION_COOKIE_NAME"]
        if self.get_cookie_secure(app) and plain in request.cookies:
            response.delete_cookie(plain, path="/", secure=True, httponly=True, samesite="Lax")
            response.vary.add("Cookie")

    def get_expiration_time(self, app: Flask, session_obj: Any):
        if session_obj.permanent and session_obj.get("_remember_me"):
            from datetime import UTC, datetime

            return datetime.now(UTC) + timedelta(days=app.config["BW"].remember_me_days)
        return super().get_expiration_time(app, session_obj)


def _host_cookie_since(cfg: Config) -> int:
    """When this instance first started with ``__Host-`` session cookies (written once, never moved)."""
    path = os.path.join(cfg.instance_dir, HOST_COOKIE_MARKER)
    now = int(time.time())
    try:
        os.makedirs(cfg.instance_dir, mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError:
        try:
            with open(path, encoding="ascii") as handle:
                text = handle.read(32).strip()
            return int(text) if text else now  # empty: another worker is writing it right now
        except (OSError, ValueError) as error:
            log.warning("Cannot read %s (%s); plain-name sessions move only if signed before now", path, error)
            return now
    except OSError as error:
        log.warning("Cannot write %s (%s); plain-name sessions move only if signed before now", path, error)
        return now
    try:
        os.write(fd, str(now).encode("ascii"))
    finally:
        os.close(fd)
    return now


class _MaintenanceGate:
    """Answer 503 while the operator's maintenance file exists (used during updates)."""

    def __init__(self, wsgi_app: Any, path: str):
        self.wsgi_app = wsgi_app
        self.path = path

    def __call__(self, environ: dict, start_response: Any):
        if self.path and os.path.exists(self.path) and not environ.get("PATH_INFO", "").startswith("/health"):
            path = environ.get("PATH_INFO", "")
            if path == "/api/v1" or path.startswith("/api/v1/"):
                request_id = uuid.uuid4().hex
                body = json.dumps({"ok": False, "code": "maintenance", "error": "The wiki is being updated.",
                                   "request_id": request_id}).encode("utf-8")
                start_response("503 Service Unavailable", [
                    ("Content-Type", "application/json"), ("Cache-Control", "no-store"),
                    ("X-Request-ID", request_id), ("Retry-After", "30"),
                    ("Content-Length", str(len(body))),
                ])
                return [body]
            body = b"BananaWiki is being updated. Please try again in a minute.\n"
            start_response("503 Service Unavailable", [
                ("Content-Type", "text/plain; charset=utf-8"),
                ("Retry-After", "30"),
                ("Content-Length", str(len(body))),
            ])
            return [body]
        return self.wsgi_app(environ, start_response)


def _apply_resource_limits(cfg: Config) -> None:
    if os.name != "posix" or not (cfg.memory_limit_mb or cfg.nofile_limit):
        return
    import resource

    try:
        if cfg.memory_limit_mb:
            ceiling = cfg.memory_limit_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (ceiling, ceiling))
        if cfg.nofile_limit:
            _soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
            target = cfg.nofile_limit if hard == resource.RLIM_INFINITY else min(cfg.nofile_limit, hard)
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, target))
    except (OSError, ValueError) as error:
        log.warning("Could not apply resource limits: %s", error)


def _configure_logging(cfg: Config) -> None:
    """Apply the level, format and log file of *cfg* to the ``bananawiki`` loggers.

    A process may build more than one app (the desktop launcher builds one at
    every start, possibly for another data folder): each follows its own
    configuration, and the log file moves with it.
    """
    root = logging.getLogger("bananawiki")
    level = {"off": logging.CRITICAL + 1, "minimal": logging.WARNING, "medium": logging.INFO,
             "verbose": logging.INFO, "debug": logging.DEBUG}[cfg.log_level]
    root.setLevel(level)
    if not getattr(root, "_bw_configured", False):
        stream = logging.StreamHandler()
        stream._bw_handler = True  # type: ignore[attr-defined]
        root.addHandler(stream)
        root.propagate = False
        root._bw_configured = True  # type: ignore[attr-defined]
    log_file = os.path.abspath(cfg.log_file) if cfg.log_level != "off" and not cfg.testing else None
    current = next((h for h in root.handlers if getattr(h, "_bw_log_file", False)), None)
    if current is not None and current.baseFilename != log_file:  # type: ignore[attr-defined]
        close_log_file()
        current = None
    if current is None and log_file:
        from logging.handlers import RotatingFileHandler

        try:
            Path(log_file).parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(log_file, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
            handler._bw_handler = handler._bw_log_file = True  # type: ignore[attr-defined]
            root.addHandler(handler)
        except OSError as error:
            root.warning("Cannot write the log file %s: %s", cfg.log_file, error)
    formatter = logformat.formatter(cfg.log_format)
    for handler in root.handlers:
        if getattr(handler, "_bw_handler", False):
            handler.setFormatter(formatter)


def close_log_file() -> None:
    """Detach and close the log file, for a server that stopped inside a longer-lived process."""
    root = logging.getLogger("bananawiki")
    for handler in [h for h in root.handlers if getattr(h, "_bw_log_file", False)]:
        root.removeHandler(handler)
        handler.close()


def open_database(cfg: Config) -> Database:
    return Database(
        cfg.database_path,
        application_id=migrations.APPLICATION_ID,
        migrations=migrations.MIGRATIONS,
        baseline=migrations.BASELINE,
        bootstrap=migrations.bootstrap,
        busy_timeout_ms=cfg.db_busy_timeout_ms,
        cache_kib=cfg.db_cache_kib,
        synchronous=cfg.db_synchronous,
    )


def discover_features() -> list[registry.Feature]:
    from . import features as package

    found = []
    for module in sorted(pkgutil.iter_modules(package.__path__), key=lambda m: m.name):
        if not module.ispkg:
            continue
        mod = importlib.import_module(f"{package.__name__}.{module.name}")
        feature = getattr(mod, "FEATURE", None)
        if isinstance(feature, registry.Feature):
            feature.package_dir = Path(mod.__file__).parent  # type: ignore[arg-type]
            found.append(feature)
    return found


def create_app(config: Config | None = None, **overrides: Any) -> Flask:
    cfg = config or load_config(**overrides)
    _configure_logging(cfg)
    _apply_resource_limits(cfg)

    app = SharedAssetsFlask(
        "bananawiki.wiki",
        root_path=str(PACKAGE_ROOT),
        template_folder="templates",
        static_folder="static",
        static_url_path="/static",
    )
    app.json = SafeJSONProvider(app)
    app.config["BW"] = cfg
    app.config.update(
        SECRET_KEY=cfg.secret_key,
        SESSION_COOKIE_NAME=cfg.session_cookie_name,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # Flask checks every session cookie's signature against this age; "remember
        # me" cookies last remember_me_days, and the server-side row decides when
        # any session really ends (auth.load_request_user).
        PERMANENT_SESSION_LIFETIME=timedelta(days=max(cfg.session_days, cfg.remember_me_days)),
        MAX_CONTENT_LENGTH=max(cfg.max_content_length, cfg.max_attachment_size, cfg.max_custom_page_video_size,
                               cfg.max_import_size if not cfg.managed_hosting else 0),
        MAX_FORM_MEMORY_SIZE=2 * 1024 * 1024,
        TEMPLATES_AUTO_RELOAD=not cfg.is_production,
        JSON_SORT_KEYS=False,
        TESTING=cfg.testing,
        PREFERRED_URL_SCHEME=cfg.preferred_url_scheme or ("https" if cfg.proxy_mode else "http"),
    )
    app.session_interface = _SessionInterface(_host_cookie_since(cfg))
    app.jinja_env.trim_blocks = True
    app.jinja_env.lstrip_blocks = True
    app.wsgi_app = web.HeadAsGet(app.wsgi_app)  # type: ignore[method-assign]
    # What 1.9.7 called /platform-oauth: a portal on that release still links there.
    app.wsgi_app = web.FormerPath(app.wsgi_app, "/platform-sso/", "/platform-oauth/")  # type: ignore[method-assign]
    if cfg.proxy_mode:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # type: ignore[method-assign]
    if cfg.maintenance_file:
        app.wsgi_app = _MaintenanceGate(app.wsgi_app, cfg.maintenance_file)  # type: ignore[method-assign]

    # Storage and schema
    from . import upgrade

    database = upgrade.prepare_storage(cfg)
    app.extensions["bananawiki.database"] = database
    # Test clients do not close responses, which would keep their places (see core.downloads).
    app.extensions["bananawiki.downloads"] = None if cfg.testing else downloads.Places(cfg.download_threads)
    app.extensions[downloads.POLICY] = downloads.Policy("bananawiki.downloads", _download_client, _downloads_refused)
    app.teardown_request(downloads.give_back)

    # Translations and features
    catalog = Catalog([PACKAGE_ROOT / "translations"], custom_dir=os.path.join(cfg.instance_dir, "translations"))
    app.extensions["bananawiki.i18n"] = catalog
    reg = registry.Registry()
    app.extensions["bananawiki.registry"] = reg
    for feature in discover_features():
        reg.add(feature)
        if feature.package_dir and (feature.package_dir / "translations").is_dir():
            catalog.add_directory(feature.package_dir / "translations")
        for blueprint in feature.blueprints:
            app.register_blueprint(blueprint)
        if feature.init_app:
            feature.init_app(app)
    from . import plugins_external

    plugins_external.load(app, reg, catalog)

    app.teardown_appcontext(close_request_session)
    _install_request_pipeline(app, cfg)
    _install_template_globals(app)
    _install_core_routes(app)
    _install_error_handlers(app)

    with app.app_context(), connection_scope(database):
        _seed_feature_rows(reg)

    app.extensions["bananawiki.scheduler"] = registry.Scheduler(app)
    app.extensions["bananawiki.limiter"] = MemoryLimiter()
    log.info("BananaWiki %s ready (database schema %s)", __version__, migrations.LATEST)
    return app


def _seed_feature_rows(reg: registry.Registry) -> None:
    """Make sure every switchable feature has its row in ``plugins``."""
    from ..core.timeutil import now_sql
    from .db import db

    existing = set(db.column("SELECT id FROM plugins"))
    for feature in reg.ordered():
        if feature.toggle == "plugin" and feature.id not in existing:
            db.execute(
                "INSERT OR IGNORE INTO plugins (id, name, version, author, description, builtin, enabled, "
                "installed_at, enabled_at) VALUES (?, ?, ?, 'BananaWiki', '', 1, ?, ?, ?)",
                (feature.id, feature.id, feature.version, 1 if feature.default_enabled else 0, now_sql(),
                 now_sql() if feature.default_enabled else None),
            )


# Request pipeline


def _view() -> Any:
    from flask import current_app

    return current_app.view_functions.get(request.endpoint or "")


def _install_request_pipeline(app: Flask, cfg: Config) -> None:
    @app.before_request
    def _request_limits():
        # Runs before CSRF, which reads the whole form: requests it refuses must
        # count against the global limit, and their bodies must be bounded.
        # MAX_CONTENT_LENGTH is the largest upload any view accepts (a site
        # import); only upload views marked @auth.large_body get it, and only for
        # a signed-in session or a bearer API call. Everyone else gets
        # BW_MAX_CONTENT_LENGTH_BYTES, so nobody can make the CSRF check spool
        # hundreds of MiB to disk before being turned away. Requests that match
        # no route (a method no rule accepts) count too: CSRF parses their
        # bodies as well.
        endpoint = request.endpoint
        static = endpoint is not None and (endpoint == "static" or endpoint.endswith(".static"))
        view = None if static else _view()
        if not static and not auth.view_stateless(view):
            limiter: MemoryLimiter = app.extensions["bananawiki.limiter"]
            if not limiter.hit(f"g:{web.client_network()}", GLOBAL_RATE_LIMIT, 60):
                return _too_many_requests()
        # Safe methods always get the small cap: no GET view expects a body,
        # but some read request.form and would parse one.
        minimum_role = None if request.method in web.SAFE_METHODS else auth.view_large_body(view)
        if minimum_role and (_valid_bearer() or auth.session_may_send_large_body(minimum_role)):
            return None
        request.max_content_length = min(app.config["MAX_CONTENT_LENGTH"], cfg.max_content_length)
        return None

    def _valid_bearer() -> bool:
        # A bearer header counts only where the API authenticates it, and only with a live token:
        # anyone can send one, and session views would let CSRF read the body first.
        if not bearer_request():
            return False
        from .features.api_service import tokens

        return tokens.authenticate(request.headers["Authorization"][7:].strip()) is not None

    @app.before_request
    def _limit_json_body():
        # CSRF may parse JSON before the authentication pipeline. Bound that
        # read as well as endpoint reads, including chunked request streams.
        if request.is_json:
            limit = min(app.config["MAX_CONTENT_LENGTH"], MAX_JSON_BYTES)
            request.max_content_length = limit
            if request.content_length is not None and request.content_length > limit:
                abort(413)
            if request.content_length is None or request.environ.get("wsgi.input_terminated"):
                # LimitedStream may return a truncated body at its boundary.
                # Read at most one extra byte, then cache only an allowed body,
                # so oversized JSON answers 413 before it reaches the decoder.
                request.max_content_length = limit + 1
                try:
                    if len(request.get_data()) > limit:
                        abort(413)
                finally:
                    request.max_content_length = limit

    def bearer_request() -> bool:
        # Only the token API authenticates bearer calls itself; every other
        # /api/ view relies on the session and the gates below.
        header = request.headers.get("Authorization", "")
        return header.lower().startswith("bearer ") and request.path.startswith("/api/v1/")

    web.install_csrf(app, exempt_when=bearer_request)
    app.extensions["bananawiki.bearer_request"] = bearer_request

    @app.before_request
    def _pipeline():
        g.request_id = uuid.uuid4().hex[:16]
        g.started = time.perf_counter()
        if cfg.run_background_jobs and not cfg.testing:
            app.extensions["bananawiki.scheduler"].start()
        if request.endpoint is None or request.endpoint == "static" or request.endpoint.endswith(".static"):
            return None  # static files (feature assets included) are public
        view = _view()
        if auth.view_stateless(view):
            return None
        access = auth.view_access(view)

        if bearer_request():
            return None  # the API authenticates and authorises bearer tokens itself

        auth.load_request_user()
        user = auth.current_user()

        if not settings.setup_done() and not auth.view_exempt(view, "setup"):
            return redirect(url_for("auth.setup"))

        # Maintenance keeps everyone but administrators out. Public views that stay open (published custom
        # pages, the API guide) are served as to an anonymous visitor of a private wiki: no page tree,
        # no page lists or excerpts in the shell around them.
        closed = settings.maintenance_active() and not auth.view_exempt(view, "maintenance") and not auth.is_admin(
            auth.real_user())
        if closed and access == "public":
            settings.close_public_mode()

        if user is None:
            if access == "public_read" and settings.public_mode_active():
                # Public mode opens these views to visitors, but maintenance mode closes them to everyone
                # but administrators: an anonymous reader must not see what a signed-in member cannot.
                if settings.maintenance_active() and not auth.view_exempt(view, "maintenance"):
                    return _maintenance()
                return None
            if access == "public":
                return None
            if g.get("session_ended") and not auth.wants_json():
                auth.flash_t("flash.session_expired", "info")
            if g.get("session_idle") and not auth.wants_json():
                auth.flash_t("flash.idle_signed_out", "info", minutes=app.config["BW"].idle_minutes)
            return auth.redirect_to_login()

        block = auth.account_block(user)
        if block and not auth.view_exempt(view, "approval") and access == "public":
            # A public view (a published custom page, the API guide) serves an account the wiki refuses
            # as an anonymous visitor: the shell around it would show the page tree and page excerpts
            # its role may read. It keeps its language, and g.real_user the sign-in for views that ask why.
            i18n.current_language()
            g.user = None
            return None
        if block and not auth.view_exempt(view, "approval"):
            if auth.wants_json():
                return jsonify({"error": i18n.t(f"auth.status.{block}.body"), "code": block}), 403
            return redirect(url_for("auth.account_status"))

        if closed:
            if access != "public":
                return _maintenance()
            i18n.current_language()
            g.user = None
            return None

        if not auth.view_exempt(view, "account_steps") and access != "public":
            step = auth.pending_account_step(user)
            if step:
                if auth.wants_json():
                    return jsonify({"error": i18n.t("error.account_step"), "code": "account_step_required",
                                    "step": step}), 403
                if request.method != "GET":
                    return auth.deny(403)
                return redirect(url_for(step))
        return None

    def _maintenance():
        if auth.wants_json():
            return jsonify({"error": i18n.t("auth.maintenance.body"), "code": "maintenance"}), 503
        return redirect(url_for("auth.maintenance"))

    @app.after_request
    def _after(response: Response) -> Response:
        response = _upload_redirect(response)
        response = downloads.hold(response, app.extensions.get("bananawiki.downloads"), _download_client(),
                                  _downloads_refused)
        policy: web.SecurityPolicy = app.extensions.setdefault("bananawiki.csp", web.SecurityPolicy())
        web.apply_security_headers(response, policy, hsts=cfg.is_production)
        # send_file's own "no-cache" (also with max_age=0) still lets caches keep a copy.
        cache = response.headers.get("Cache-Control", "")
        static = request.endpoint == "static" or (request.endpoint or "").endswith(".static")
        signed_in = g.get("user") or g.get("real_user")
        if signed_in and not static and not any(word in cache for word in ("private", "no-store", "public")):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers.pop("Expires", None)
        response.headers.setdefault("X-Request-ID", g.get("request_id", ""))
        return response


def _upload_redirect(response: Response) -> Response:
    """A form sent by script with a progress bar (``X-BW-Upload: 1``) gets ``{"redirect": url}`` instead of a 3xx.

    The browser would follow a redirect inside the script's request, and the
    page it then loads would show (and use up) the flash messages; the
    script goes to the address itself instead. Cookies the view set stay.
    """
    if request.headers.get("X-BW-Upload") != "1" or response.status_code not in (301, 302, 303, 307, 308):
        return response
    location = response.headers.get("Location", "")
    if not location:
        return response
    answer = jsonify({"redirect": location})
    for value in response.headers.getlist("Set-Cookie"):
        answer.headers.add("Set-Cookie", value)
    return answer


def _download_client() -> str:
    """Whose share of the download places a response takes: the signed-in account, else the network."""
    user = g.get("real_user") or g.get("user")
    return f"user:{user['id']}" if user else f"network:{web.client_network()}"


def _downloads_refused(status: int) -> Response:
    """503 while the process sends as many large responses as it may, 429 while the client sends its share."""
    if auth.wants_json():
        body = {"error": i18n.t(f"error.{status}.body"), "code": "server_busy" if status == 503 else "too_many_requests"}
        return make_response(jsonify(body), status)
    return make_response(render_template("errors/error.html", code=status), status)


def _too_many_requests():
    if auth.wants_json():
        return jsonify({"error": i18n.t("error.429.body")}), 429
    return render_template("errors/error.html", code=429), 429


# Templates


def _install_template_globals(app: Flask) -> None:
    from . import templating

    templating.install(app)


# Core routes


def _install_core_routes(app: Flask) -> None:
    cfg: Config = app.config["BW"]

    @app.get("/health")
    @app.get("/healthz")
    @auth.stateless
    def health():
        database: Database = app.extensions["bananawiki.database"]
        try:
            conn = database.connect()
            try:
                conn.execute("SELECT 1").fetchone()
            finally:
                conn.close()
        except Exception as error:  # noqa: BLE001
            log.error("Health check failed: %s", error)
            return jsonify({"status": "unavailable"}), 503
        return jsonify({"status": "ok"})

    @app.get("/robots.txt")
    @auth.public
    @auth.exempt("setup", "maintenance", "account_steps", "approval")
    def robots():
        allowed = settings.public_mode_active()
        body = "User-agent: *\n" + ("Disallow: /admin\nDisallow: /api/\n" if allowed else "Disallow: /\n")
        return Response(body, mimetype="text/plain")

    @app.get("/static/uploads/<path:filename>")
    @auth.public_read
    def uploaded_file(filename: str):
        """Images embedded in pages (the URL shape is stored in page content)."""
        from . import storage

        return storage.send("uploads", filename, inline=True, max_age=86400)

    @app.get("/static/favicons/<path:filename>")
    @auth.public
    @auth.exempt("setup", "maintenance", "account_steps", "approval")
    def favicon_file(filename: str):
        from . import storage

        bundled = Path(app.static_folder or "") / "favicons"
        try:
            found = "/" not in filename and (bundled / filename).is_file()
        except (OSError, ValueError):  # a name longer than the file system allows, or with a null byte
            found = False
        if found:
            return send_from_directory(bundled, filename, max_age=86400)
        if filename.startswith("custom_"):
            return storage.send("favicons", filename, inline=True, max_age=86400)
        return Response(status=404)

    @app.get("/favicon.ico")
    @auth.public
    @auth.exempt("setup", "maintenance", "account_steps", "approval")
    def favicon_ico():
        from . import templating

        return redirect(templating.favicon_url())

    @app.get("/source")
    @auth.stateless
    def source_code():
        """AGPL section 13: where to get the corresponding source."""
        return redirect(cfg.source_url)


def _install_error_handlers(app: Flask) -> None:
    def api_failure(code: int, name: str, message: str):
        # Framework and storage failures also obey the API's error contract.
        # Keep this response independent of translations/settings: those may
        # be the database read that failed in the first place.
        g.request_id = g.get("request_id") or uuid.uuid4().hex[:16]
        response = jsonify({"ok": False, "code": name, "error": message, "request_id": g.request_id})
        response.status_code = code
        response.headers["Cache-Control"] = "no-store"
        return response

    def load_page_user() -> None:
        # Hooks that run before the pipeline (CSRF, body size) and routing errors
        # fail before it signs the account in, and public views (the custom page
        # catch-all answering unknown addresses among them) skip its gates. The page
        # still uses the account's language, but only an account the pipeline would
        # let in gets the navigation.
        try:
            if "user" not in g:
                g.pop("lang", None)
                auth.load_request_user()
            i18n.current_language()
            user = auth.current_user()
            if settings.maintenance_active() and not auth.is_admin(auth.real_user()):
                settings.close_public_mode()
                g.user = None
            if user is not None and (auth.account_block(user) or auth.pending_account_step(user)):
                g.user = None
        except Exception:  # noqa: BLE001 - the error page itself must never fail
            g.user = None

    def describe(error: HTTPException) -> str | None:
        """The text a view chose for *error*, or None to use the catalogue's text for the status."""
        if isinstance(error, web.CsrfRejected):
            return i18n.t("error.csrf_expired")
        # Werkzeug's stock descriptions are English.
        return None if error.description == type(error).description else error.description

    @app.errorhandler(HTTPException)
    def _http_error(error: HTTPException):
        code = error.code or 500
        if request.path == "/api/v1" or request.path.startswith("/api/v1/"):
            name = "body_too_large" if code == 413 else "internal_error" if code >= 500 else error.name.lower().replace(" ", "_")
            response = api_failure(code, name, error.name)
            for header, value in error.get_headers():
                if header.lower() not in {"content-type", "content-length"}:
                    response.headers.add(header, value)
            return response
        load_page_user()
        if auth.wants_json():
            try:
                message = describe(error) or i18n.t(f"error.{code}.body", i18n.t("error.generic.body"))
            except Exception:  # noqa: BLE001 - translations read settings, which may be what failed
                message = error.description or error.name
            return jsonify({"error": message}), code
        try:
            return render_template("errors/error.html", code=code, description=describe(error)), code
        except Exception:  # noqa: BLE001 - the error page itself must never fail
            return Response(f"{code} {error.name}", status=code, mimetype="text/plain")

    @app.errorhandler(Exception)
    def _unexpected(error: Exception):
        if isinstance(error, HTTPException):
            return _http_error(error)
        if isinstance(error, OverflowError):
            # A number from the request (page, offset, id) too large for SQLite.
            return _http_error(BadRequest())
        if isinstance(error, DatabaseUnavailable) or is_unavailable(error):
            log.error("Storage unavailable: %s", error)
            code, message = 503, "The wiki's storage is temporarily unavailable. Try again shortly."
        else:
            log.exception("Unhandled error on %s %s (request %s)", request.method, request.path, g.get("request_id"))
            code, message = 500, "Something went wrong. The error has been logged."
        if request.path == "/api/v1" or request.path.startswith("/api/v1/"):
            return api_failure(code, "storage_unavailable" if code == 503 else "internal_error", message)
        if auth.wants_json():
            try:
                text = i18n.t(f"error.{code}.body")
            except Exception:  # noqa: BLE001 - translations read settings, which may be what failed
                text = message
            return jsonify({"error": text, "request_id": g.get("request_id")}), code
        try:
            return render_template("errors/error.html", code=code), code
        except Exception:  # noqa: BLE001
            return Response(message, status=code, mimetype="text/plain")


__all__ = ["create_app", "open_database", "i18n"]
