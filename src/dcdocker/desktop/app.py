"""Entry point of ``dcdocker-desktop`` (ADR-0002)."""

from importlib import resources
import logging
import os
import shutil
import signal
import subprocess
import sys
import traceback
from pathlib import Path

APP_ID = "dcdocker"
MISSING_EXTRA = (
    "The dcdocker desktop app needs the 'desktop' extra (PySide6).\n"
    "From a checkout, run it with: make desktop\n"
    "or install the package with its extra: pip install '.[desktop]'"
)
LOGGER = logging.getLogger("dcdocker.desktop")


def icon_path():
    """Return the packaged application icon."""
    return resources.files("dcdocker.desktop").joinpath("dcdocker.svg")


def instance_name():
    """Per-user single-instance socket (PRD F7).

    Prefer the private ``$XDG_RUNTIME_DIR`` so other users cannot take the
    name; fall back to a per-user name in Qt's temporary directory.
    """
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if os.path.isabs(runtime) and os.path.isdir(runtime):
        return os.path.join(runtime, "dcdocker-desktop.sock")
    user = os.getuid() if hasattr(os, "getuid") else os.environ.get("USERNAME", "user")
    return f"dcdocker-desktop-{user}"


def create_application(argv=None):
    """Create the QApplication with the desktop identity used by the launcher."""
    # pylint: disable=import-outside-toplevel
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    application = QApplication(sys.argv if argv is None else argv)
    application.setApplicationName(APP_ID)
    application.setApplicationDisplayName("dcdocker")
    # Matches dcdocker.desktop, so the taskbar groups the window under its icon.
    application.setDesktopFileName(APP_ID)
    application.setQuitOnLastWindowClosed(True)
    with resources.as_file(icon_path()) as path:
        application.setWindowIcon(QIcon(str(path)))
    return application


def raise_existing_instance(name=None, timeout_ms=500):
    """Ask a running instance to raise its window; return True if one answered."""
    from PySide6.QtNetwork import QLocalSocket  # pylint: disable=import-outside-toplevel

    socket = QLocalSocket()
    socket.connectToServer(name or instance_name())
    if not socket.waitForConnected(timeout_ms):
        return False
    socket.write(b"raise\n")
    socket.waitForBytesWritten(timeout_ms)
    socket.disconnectFromServer()
    return True


def claim_instance(name=None):
    """Become the single instance; return the server, or None if another answered.

    Ask first: with access options set, Qt's ``listen()`` replaces an existing
    socket instead of failing, which would steal a running instance's socket.
    A socket that nobody answers on is left over from a crash and is replaced.
    Two launches within the same few milliseconds can still both start.
    """
    # pylint: disable=import-outside-toplevel
    from PySide6.QtNetwork import QLocalServer

    name = name or instance_name()
    if raise_existing_instance(name):
        return None
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if not server.listen(name):
        QLocalServer.removeServer(name)
    if not server.isListening() and not server.listen(name):
        LOGGER.warning("single-instance socket unavailable: %s", server.errorString())
    return server


def listen_for_instances(window, name=None, server=None):
    """Raise ``window`` when another launch connects; return the server."""
    server = server if server is not None else claim_instance(name)
    if server is None:
        return None
    server.setParent(window)

    def accept():
        while server.hasPendingConnections():
            connection = server.nextPendingConnection()
            connection.disconnected.connect(connection.deleteLater)
            LOGGER.info("second launch: raising the existing window")
            window.bring_to_front()

    server.newConnection.connect(accept)
    return server


def install_signal_handlers(window):
    """SIGTERM/SIGINT quit like closing the window, without the dialog (ADR-0002)."""
    from PySide6.QtCore import QTimer  # pylint: disable=import-outside-toplevel

    def handle(signum, _frame):
        LOGGER.info("signal %s: quitting", signum)
        QTimer.singleShot(0, lambda: window.request_quit(confirm=False))

    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        number = getattr(signal, name, None)
        if number is not None:
            signal.signal(number, handle)
    # Python runs signal handlers between bytecodes; wake it up regularly.
    timer = QTimer(window, interval=250)
    timer.timeout.connect(lambda: None)
    timer.start()
    return timer


def install_exception_hook(window):
    """Log unexpected errors and show them instead of losing them (ADR-0002).

    Only one error dialog is shown at a time; errors raised while it is open
    (for example by a repeating timer) are logged only.
    """
    from PySide6.QtWidgets import QMessageBox  # pylint: disable=import-outside-toplevel

    showing = []

    def hook(kind, value, trace):
        LOGGER.error("unexpected error", exc_info=(kind, value, trace))
        if showing:
            return
        showing.append(True)
        timer = getattr(window, "poll_timer", None)
        try:
            if timer is not None:
                timer.stop()
            box = QMessageBox(QMessageBox.Icon.Critical, "dcdocker error",
                              f"An unexpected error occurred: {value}\n"
                              "Details are in the diagnostics log.")
            box.setDetailedText("".join(traceback.format_exception(kind, value, trace)))
            box.exec()
        except Exception:  # pylint: disable=broad-exception-caught
            LOGGER.exception("could not show the error dialog")
        finally:
            showing.clear()
            try:
                if timer is not None and window.session.active:
                    timer.start()
            except RuntimeError:  # The window is already gone.
                pass

    sys.excepthook = hook
    return hook


def missing_platform_libraries():
    """Return system libraries the Qt X11 plugin cannot find (empty if fine).

    The PySide6 wheel bundles Qt but relies on a few system libraries such as
    ``libxcb-cursor0``; without them the window fails to open on X11.
    """
    # pylint: disable=import-outside-toplevel
    from PySide6.QtCore import QLibraryInfo

    plugin = (Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath))
              / "platforms" / "libqxcb.so")
    ldd = shutil.which("ldd")
    if not plugin.is_file() or ldd is None:
        return []
    try:
        output = subprocess.run([ldd, str(plugin)], capture_output=True, text=True,
                                timeout=30, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return sorted({line.split()[0] for line in output.splitlines() if "not found" in line})


def check_runtime():
    """``dcdocker-desktop --check``: verify Qt loads; warn about missing libraries."""
    try:
        # pylint: disable=import-outside-toplevel
        from PySide6.QtCore import qVersion
        from PySide6.QtWidgets import QApplication
    except ImportError as error:
        print(f"error: PySide6 cannot be imported: {error}", file=sys.stderr)
        return 1
    # Always offscreen: the check must work without a display, even when the
    # user selected another platform (QT_QPA_PLATFORM=xcb on Wayland).
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    application = QApplication.instance() or QApplication(["dcdocker-desktop", "--check"])
    print(f"Qt {qVersion()} loads ({application.platformName()} platform).")
    missing = missing_platform_libraries()
    if missing:
        print("warning: the Qt X11 plugin cannot find: " + ", ".join(missing),
              file=sys.stderr)
        print("warning: install them (Debian/Ubuntu: libxcb-cursor0 and the other "
              "libxcb-* packages) or the window will not open on X11.", file=sys.stderr)
    return 0


def main(argv=None):
    """Start the desktop app; return its exit code."""
    arguments = sys.argv if argv is None else argv
    if "--check" in arguments[1:]:
        return check_runtime()
    try:
        # pylint: disable-next=import-outside-toplevel,unused-import
        import PySide6.QtWidgets  # noqa: F401
    except ImportError:
        print(MISSING_EXTRA, file=sys.stderr)
        return 2
    # pylint: disable=import-outside-toplevel
    from dcdocker.desktop.session import setup_logging
    from dcdocker.desktop.window import MainWindow

    application = create_application(argv)
    server = claim_instance()
    if server is None:  # Another instance is running and was raised.
        return 0
    log_path = setup_logging()
    LOGGER.info("dcdocker-desktop started (diagnostics: %s)", log_path)
    window = MainWindow()
    listen_for_instances(window, server=server)
    install_signal_handlers(window)
    install_exception_hook(window)
    window.show()
    code = application.exec()
    LOGGER.info("dcdocker-desktop exited with %s", code)
    return code


if __name__ == "__main__":
    sys.exit(main())
