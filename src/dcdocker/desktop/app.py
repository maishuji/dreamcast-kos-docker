"""Entry point of ``dcdocker-desktop``."""

from importlib import resources
import sys

APP_ID = "dcdocker"
MISSING_EXTRA = (
    "The dcdocker desktop app needs the 'desktop' extra (PySide6).\n"
    "Install it with: uv tool install 'dreamcast-kos-docker[desktop]'\n"
    "or, from a checkout: make install-bundle && sudo make install"
)


def icon_path():
    """Return the packaged application icon."""
    return resources.files("dcdocker.desktop").joinpath("dcdocker.svg")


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
    with resources.as_file(icon_path()) as path:
        application.setWindowIcon(QIcon(str(path)))
    return application


def main(argv=None):
    """Start the desktop app; return its exit code."""
    try:
        # pylint: disable-next=import-outside-toplevel,unused-import
        import PySide6.QtWidgets  # noqa: F401
    except ImportError:
        print(MISSING_EXTRA, file=sys.stderr)
        return 2
    from dcdocker.desktop.window import MainWindow  # pylint: disable=import-outside-toplevel

    application = create_application(argv)
    window = MainWindow()
    window.show()
    return application.exec()


if __name__ == "__main__":
    sys.exit(main())
