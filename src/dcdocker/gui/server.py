"""Loopback HTTP server for the local dcdocker browser shell."""

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
import json
import secrets
import signal
import socket
from urllib.parse import parse_qs, unquote, urlsplit
import webbrowser

from dcdocker import service
from dcdocker import jobs
from dcdocker.gui import routes


LOOPBACK_HOSTS = frozenset(("127.0.0.1", "localhost", "::1"))
MAX_BODY_BYTES = 64 * 1024
STATIC_TYPES = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
}


def validate_host(host):
    """Reject non-loopback binds until authenticated remote access exists."""
    if host not in LOOPBACK_HOSTS:
        raise ValueError("GUI host must be loopback (127.0.0.1, localhost, or ::1)")
    return host


def _static_file(name):
    if name not in STATIC_TYPES:
        return None
    return resources.files("dcdocker.gui").joinpath("static", name)


class GuiRequestHandler(BaseHTTPRequestHandler):
    """Serve the static shell and protected JSON API."""

    server_version = "dcdocker-gui/1"

    def do_GET(self):  # pylint: disable=invalid-name,too-many-return-statements
        """Route a GET request without exposing arbitrary filesystem paths."""
        request = urlsplit(self.path)
        if request.path == "/":
            return self._static("index.html")
        if request.path.startswith("/static/"):
            return self._static(request.path.removeprefix("/static/"))
        if not self._authorized():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "invalid GUI token"})
        if request.path == "/api/health":
            return self._json(HTTPStatus.OK, {
                "status": "ok",
                "build_types": ["dc-chain", "kos-image"],
            })
        if request.path == "/api/profiles":
            return self._api(lambda: routes.profile_query(request.query))
        if request.path.startswith("/api/snapshots/"):
            source = unquote(request.path.removeprefix("/api/snapshots/"))
            return self._api(lambda: routes.snapshot_query(source, request.query))
        if request.path.startswith("/api/jobs/"):
            job_id = unquote(request.path.removeprefix("/api/jobs/"))
            return self._api(lambda: self.server.job_manager.get(
                job_id, _log_offset(request.query)))
        return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self):  # pylint: disable=invalid-name,too-many-return-statements
        """Handle preview and asynchronous build-job endpoints."""
        request = urlsplit(self.path)
        if (request.path not in ("/api/plan", "/api/jobs")
                and not request.path.startswith("/api/jobs/")):
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        if not self._authorized():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "invalid GUI token"})
        try:
            payload = self._read_json()
        except service.ServiceInputError as error:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        if request.path == "/api/plan":
            return self._api(lambda: routes.plan_payload(payload))
        if request.path == "/api/jobs":
            return self._api(lambda: self.server.job_manager.start(payload),
                             HTTPStatus.ACCEPTED)
        if request.path.endswith("/cancel"):
            job_id = unquote(request.path.removeprefix("/api/jobs/").removesuffix("/cancel"))
            return self._api(lambda: self.server.job_manager.cancel(job_id))
        return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def _authorized(self):
        return secrets.compare_digest(
            self.headers.get("X-DCDocker-Token", "").encode("utf-8", "surrogateescape"),
            self.server.token.encode("utf-8"),
        )

    def _read_json(self):
        length = self.headers.get("Content-Length")
        if length is None:
            raise service.ServiceInputError("Content-Length header is required")
        try:
            size = int(length)
        except ValueError as error:
            raise service.ServiceInputError("Content-Length must be an integer") from error
        if size < 0 or size > MAX_BODY_BYTES:
            raise service.ServiceInputError(
                f"Request body must be between 0 and {MAX_BODY_BYTES} bytes"
            )
        body = self.rfile.read(size)
        if len(body) != size:
            raise service.ServiceInputError("Request body ended before Content-Length")
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise service.ServiceInputError("Request body must be valid JSON") from error

    def _api(self, callback, status=HTTPStatus.OK):
        try:
            payload = callback()
        except (service.ServiceInputError, jobs.JobError) as error:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        return self._json(status, payload)

    def _static(self, name):
        resource = _static_file(name)
        if resource is None:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        try:
            body = resource.read_bytes()
        except (OSError, ValueError):
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        return self._send(HTTPStatus.OK, STATIC_TYPES[name], body)

    def _json(self, status, payload):
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        return self._send(status, "application/json; charset=utf-8", body)

    def _send(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'"
        )
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # pylint: disable=redefined-builtin,unused-argument
        """Keep request logs out of the build output stream."""
        return


def _log_offset(query):
    """Parse the optional ``since`` log-line number of a job request."""
    values = parse_qs(query).get("since")
    if not values:
        return None
    try:
        since = int(values[-1])
    except ValueError as error:
        raise service.ServiceInputError("since must be a non-negative integer") from error
    if since < 0:
        raise service.ServiceInputError("since must be a non-negative integer")
    return since


class GuiServer(ThreadingHTTPServer):
    """Threaded local server carrying the per-process browser capability token."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, host, port, token=None):
        validate_host(host)
        if ":" in host:
            self.address_family = socket.AF_INET6
        super().__init__((host, port), GuiRequestHandler)
        self.token = token or secrets.token_urlsafe(32)
        self.job_manager = jobs.JobManager()

    @property
    def url(self):
        """Return the browser URL containing the token for the initial page."""
        host = self.server_address[0]
        if ":" in host:
            host = f"[{host}]"
        return f"http://{host}:{self.server_address[1]}/?token={self.token}"


def create_server(host="127.0.0.1", port=0, token=None):
    """Create a configured server without starting a thread or opening a browser."""
    return GuiServer(host, port, token)


def serve(host="127.0.0.1", port=0, *, open_browser=True):
    """Run the local GUI until interrupted."""
    server = create_server(host, port)
    previous = _interrupt_on_termination()
    try:
        print(f"dcdocker GUI: {server.url}")
        if open_browser:
            webbrowser.open(server.url)
        server.serve_forever()
    except KeyboardInterrupt:
        print("GUI stopping...")
    finally:
        server.server_close()
        if not server.job_manager.shutdown():
            print("The active build did not stop in time; check `docker ps`.")
        _restore_signals(previous)
    print("GUI stopped.")


def _raise_interrupt(_signum, _frame):
    raise KeyboardInterrupt


def _interrupt_on_termination():
    """Treat SIGTERM/SIGHUP (closed terminal) like Ctrl+C so builds are cancelled."""
    previous = {}
    for name in ("SIGTERM", "SIGHUP"):
        number = getattr(signal, name, None)
        if number is not None:
            previous[number] = signal.signal(number, _raise_interrupt)
    return previous


def _restore_signals(previous):
    for number, handler in previous.items():
        signal.signal(number, handler)
