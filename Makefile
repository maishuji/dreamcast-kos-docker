UV ?= uv
# Development and checks include the optional desktop GUI (PySide6).
DEV_RUN = $(UV) run --locked --extra desktop

# System-wide installation layout. Override PREFIX for another location and
# DESTDIR to stage the files for a package.
PREFIX ?= /usr/local
DESTDIR ?=
BINDIR ?= $(PREFIX)/bin
LIBDIR ?= $(PREFIX)/lib
DATADIR ?= $(PREFIX)/share
APPDIR = $(LIBDIR)/dcdocker
# Interpreter used by the installed environment. It must be readable by every
# user, so give an executable path rather than a version request: uv would
# otherwise accept any Python 3 on PATH, including pyenv or conda under $HOME.
INSTALL_PYTHON ?= /usr/bin/python3
# The bundle includes the desktop app (PySide6, about 245 MB). Set
# INSTALL_EXTRAS= for a CLI-only install without the desktop launcher.
INSTALL_EXTRAS ?= --extra desktop

STAGE_DIR = build/install
STAGE_VENV = $(STAGE_DIR)/dcdocker
STAGE_STAMP = $(STAGE_DIR)/.stamp
PACKAGE_SOURCES := Makefile pyproject.toml uv.lock \
	$(shell find src/dcdocker -type f -not -path '*/__pycache__/*')

.PHONY: gui desktop lint ruff test test-package create-env create-dev-env \
	install-bundle install uninstall clean-install-bundle

gui:
	$(UV) run --locked --no-dev dcdocker gui --web

# Run the native desktop app from the checkout (needs the desktop extra).
desktop:
	$(UV) run --locked --no-dev --extra desktop dcdocker-desktop

lint: ruff
	$(DEV_RUN) python -m pylint src/dcdocker src/dcdocker/assets/kos-ready/source_build.py build_dc_toolchain_image.py build_dc_kos_full_image.py tests

ruff:
	$(DEV_RUN) ruff check src/dcdocker src/dcdocker/assets/kos-ready/source_build.py build_dc_toolchain_image.py build_dc_kos_full_image.py tests

test:
	QT_QPA_PLATFORM=offscreen $(DEV_RUN) python -m unittest discover -s tests -v

test-package:
	DCDOCKER_TEST_PACKAGES=1 $(UV) run --locked python -m unittest discover -s tests -p test_package_install.py -v

create-env:
	$(UV) sync --locked --no-dev

create-dev-env:
	$(UV) sync --locked --extra desktop

# Build a relocatable environment containing the locked runtime dependencies
# and a non-editable copy of dcdocker. Run it as your user before
# `sudo make install` so root does not need uv.
# The bundle is rebuilt when INSTALL_EXTRAS differs from the one it was built
# with, so switching between the desktop and CLI-only bundles just works.
install-bundle:
	@if [ "$$(cat $(STAGE_DIR)/.extras 2>/dev/null)" != "$(INSTALL_EXTRAS)" ]; then \
		rm -f $(STAGE_STAMP); \
	fi
	@$(MAKE) --no-print-directory $(STAGE_STAMP)

$(STAGE_STAMP): $(PACKAGE_SOURCES)
	rm -rf $(STAGE_VENV)
	$(UV) venv --quiet --relocatable --no-managed-python \
		--python $(INSTALL_PYTHON) $(STAGE_VENV)
	@# --reinstall-package: uv caches the wheel it builds from this project and
	@# only invalidates it when pyproject.toml changes, so edits under src/
	@# would otherwise be silently dropped from the bundle.
	UV_PROJECT_ENVIRONMENT=$(abspath $(STAGE_VENV)) $(UV) sync --quiet --locked \
		--no-dev --no-editable --compile-bytecode --no-managed-python \
		--reinstall-package dreamcast-kos-docker \
		--python $(INSTALL_PYTHON) $(INSTALL_EXTRAS)
	@if ! diff -rq -x __pycache__ src/dcdocker \
			$(STAGE_VENV)/lib/python3*/site-packages/dcdocker > /dev/null; then \
		echo "error: the bundled dcdocker does not match src/dcdocker." >&2; \
		exit 1; \
	fi
	$(STAGE_VENV)/bin/dcdocker --help > /dev/null
	@case "$(INSTALL_EXTRAS)" in *desktop*) \
		$(STAGE_VENV)/bin/dcdocker-desktop --check;; \
	esac
	echo "$(INSTALL_EXTRAS)" > $(STAGE_DIR)/.extras
	touch $@

# Never rebuild here: under sudo that would run uv as root and leave a
# root-owned build/ directory behind.
install:
	@if ! $(MAKE) --no-print-directory -q $(STAGE_STAMP); then \
		echo "error: the install bundle is missing or out of date." >&2; \
		echo "Run 'make install-bundle' as your user, then 'sudo make install'." >&2; \
		exit 1; \
	fi
	rm -rf $(DESTDIR)$(APPDIR)
	install -d $(DESTDIR)$(LIBDIR) $(DESTDIR)$(BINDIR)
	cp -R $(STAGE_VENV) $(DESTDIR)$(APPDIR)
	chmod -R u+rwX,go+rX,go-w $(DESTDIR)$(APPDIR)
	ln -sfn $(APPDIR)/bin/dcdocker $(DESTDIR)$(BINDIR)/dcdocker
	@# The desktop launcher is installed only when the bundle has the desktop app.
	@case "$$(cat $(STAGE_DIR)/.extras 2>/dev/null)" in *desktop*) \
		set -e; \
		ln -sfn $(APPDIR)/bin/dcdocker-desktop $(DESTDIR)$(BINDIR)/dcdocker-desktop; \
		install -d $(DESTDIR)$(DATADIR)/applications; \
		sed 's|@BINDIR@|$(BINDIR)|g' packaging/linux/dcdocker.desktop.in \
			> $(DESTDIR)$(DATADIR)/applications/dcdocker.desktop; \
		chmod 644 $(DESTDIR)$(DATADIR)/applications/dcdocker.desktop; \
		install -Dm644 src/dcdocker/desktop/dcdocker.svg \
			$(DESTDIR)$(DATADIR)/icons/hicolor/scalable/apps/dcdocker.svg; \
		echo "Installed the dcdocker desktop app and its launcher.";; \
	*) \
		rm -f $(DESTDIR)$(BINDIR)/dcdocker-desktop \
			$(DESTDIR)$(DATADIR)/applications/dcdocker.desktop \
			$(DESTDIR)$(DATADIR)/icons/hicolor/scalable/apps/dcdocker.svg; \
		echo "Installed the dcdocker CLI only (bundle built without the desktop extra).";; \
	esac
	@if [ -z "$(DESTDIR)" ]; then \
		update-desktop-database -q $(DATADIR)/applications 2>/dev/null || true; \
		gtk-update-icon-cache -q -t $(DATADIR)/icons/hicolor 2>/dev/null || true; \
	fi

uninstall:
	rm -f $(DESTDIR)$(BINDIR)/dcdocker $(DESTDIR)$(BINDIR)/dcdocker-desktop
	rm -rf $(DESTDIR)$(APPDIR)
	rm -f $(DESTDIR)$(DATADIR)/applications/dcdocker.desktop
	rm -f $(DESTDIR)$(DATADIR)/icons/hicolor/scalable/apps/dcdocker.svg
	@if [ -z "$(DESTDIR)" ]; then \
		update-desktop-database -q $(DATADIR)/applications 2>/dev/null || true; \
		gtk-update-icon-cache -q -t $(DATADIR)/icons/hicolor 2>/dev/null || true; \
	fi

clean-install-bundle:
	rm -rf $(STAGE_DIR)
