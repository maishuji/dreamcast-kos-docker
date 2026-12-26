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
# Interpreter of the installed environment (ADR-0008). Empty, the default,
# bundles a standalone CPython $(BUNDLED_PYTHON) under $(APPDIR)/python, so the
# install depends neither on the distribution's Python nor on anything under
# $HOME. Set it to an executable path to use an existing interpreter instead,
# e.g. INSTALL_PYTHON=/usr/bin/python3. Give a path, not a version request: uv
# would otherwise accept any Python 3 on PATH, including pyenv or conda under
# $HOME, which other users may not be able to read.
INSTALL_PYTHON ?=
# Exact patch release, raised on purpose (security fixes, ADR-0008).
BUNDLED_PYTHON ?= 3.15.3
BUNDLED_MINOR = $(word 1,$(subst ., ,$(BUNDLED_PYTHON))).$(word 2,$(subst ., ,$(BUNDLED_PYTHON)))
# The bundle includes the desktop app (PySide6, about 245 MB). Set
# INSTALL_EXTRAS= for a CLI-only install without the desktop launcher.
INSTALL_EXTRAS ?= --extra desktop

STAGE_DIR = build/install
STAGE_VENV = $(STAGE_DIR)/dcdocker
STAGE_STAMP = $(STAGE_DIR)/.stamp
STAGE_DOWNLOAD = $(STAGE_DIR)/python-download
STAGE_PYTHON = $(STAGE_VENV)/python
# What the bundle was built with; install-bundle rebuilds it when this changes.
BUNDLE_CONFIG = extras=$(INSTALL_EXTRAS) python=$(if $(strip $(INSTALL_PYTHON)),$(INSTALL_PYTHON),bundled-$(BUNDLED_PYTHON))
# Parts of the standalone CPython the app never uses: Tk, IDLE, pip, headers.
BUNDLE_PRUNE = $(addprefix $(STAGE_PYTHON)/,include share/man bin/idle3 \
	bin/idle$(BUNDLED_MINOR) bin/pip bin/pip3 bin/pip$(BUNDLED_MINOR) \
	lib/itcl* lib/tcl* lib/tk* lib/thread* lib/libtcl* \
	lib/python$(BUNDLED_MINOR)/tkinter lib/python$(BUNDLED_MINOR)/idlelib \
	lib/python$(BUNDLED_MINOR)/turtledemo lib/python$(BUNDLED_MINOR)/ensurepip \
	lib/python$(BUNDLED_MINOR)/lib-dynload/_tkinter.* \
	lib/python$(BUNDLED_MINOR)/site-packages/pip lib/python$(BUNDLED_MINOR)/site-packages/pip-*)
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
# The bundle is rebuilt when INSTALL_EXTRAS, INSTALL_PYTHON or BUNDLED_PYTHON
# differ from what it was built with, so switching just works.
install-bundle:
	@if [ "$$(cat $(STAGE_DIR)/.config 2>/dev/null)" != "$(BUNDLE_CONFIG)" ]; then \
		rm -f $(STAGE_STAMP); \
	fi
	@$(MAKE) --no-print-directory $(STAGE_STAMP)

$(STAGE_STAMP): $(PACKAGE_SOURCES)
	rm -rf $(STAGE_VENV) $(STAGE_DOWNLOAD)
ifneq ($(strip $(INSTALL_PYTHON)),)
	$(UV) venv --quiet --relocatable --no-managed-python \
		--python $(INSTALL_PYTHON) $(STAGE_VENV)
else
	@# --no-bin: do not add a python$(BUNDLED_MINOR) command to ~/.local/bin.
	$(UV) python install --quiet --no-bin --install-dir $(abspath $(STAGE_DOWNLOAD)) \
		$(BUNDLED_PYTHON)
	$(UV) venv --quiet --relocatable --python \
		$(abspath $(STAGE_DOWNLOAD))/cpython-$(BUNDLED_PYTHON)-*/bin/python$(BUNDLED_MINOR) \
		$(STAGE_VENV)
	mv $(STAGE_DOWNLOAD)/cpython-$(BUNDLED_PYTHON)-* $(STAGE_PYTHON)
	@# uv also leaves a lock, a temporary folder and a minor-version link here.
	rm -rf $(STAGE_DOWNLOAD)
	rm -rf $(BUNDLE_PRUNE)
	@# A relative link works in the stage and once installed; pyvenv.cfg needs
	@# an absolute home, which make install rewrites to the installed path.
	ln -sfn ../python/bin/python$(BUNDLED_MINOR) $(STAGE_VENV)/bin/python
	sed -i 's|^home = .*|home = $(abspath $(STAGE_PYTHON))/bin|' $(STAGE_VENV)/pyvenv.cfg
endif
	@# --reinstall-package: uv caches the wheel it builds from this project and
	@# only invalidates it when pyproject.toml changes, so edits under src/
	@# would otherwise be silently dropped from the bundle.
	UV_PROJECT_ENVIRONMENT=$(abspath $(STAGE_VENV)) $(UV) sync --quiet --locked \
		--no-dev --no-editable --compile-bytecode --no-managed-python \
		--reinstall-package dreamcast-kos-docker \
		--python $(abspath $(STAGE_VENV))/bin/python $(INSTALL_EXTRAS)
	@if ! diff -rq -x __pycache__ src/dcdocker \
			$(STAGE_VENV)/lib/python3*/site-packages/dcdocker > /dev/null; then \
		echo "error: the bundled dcdocker does not match src/dcdocker." >&2; \
		exit 1; \
	fi
	$(STAGE_VENV)/bin/dcdocker --help > /dev/null
ifeq ($(strip $(INSTALL_PYTHON)),)
	@$(STAGE_VENV)/bin/python -I -c 'import os, sys; \
		assert os.path.realpath(sys.base_prefix) == os.path.realpath("$(STAGE_PYTHON)"), \
			sys.base_prefix; \
		assert sys.version.startswith("$(BUNDLED_PYTHON) "), sys.version' || { \
		echo "error: the bundle does not run on its own CPython $(BUNDLED_PYTHON)." >&2; \
		exit 1; }
	@# uv sync must not have replaced the relative link with one into the stage.
	@[ "$$(readlink $(STAGE_VENV)/bin/python)" = "../python/bin/python$(BUNDLED_MINOR)" ] || { \
		echo "error: bin/python is not the relative link to the bundled CPython." >&2; \
		exit 1; }
endif
	@case "$(INSTALL_EXTRAS)" in *desktop*) \
		$(STAGE_VENV)/bin/dcdocker-desktop --check;; \
	esac
	echo "$(INSTALL_EXTRAS)" > $(STAGE_DIR)/.extras
	echo "$(BUNDLE_CONFIG)" > $(STAGE_DIR)/.config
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
	@# A bundled CPython: point the environment at its installed path, never
	@# at DESTDIR, which only stages the files for a package.
	if [ -d $(DESTDIR)$(APPDIR)/python ]; then \
		sed -i 's|^home = .*|home = $(APPDIR)/python/bin|' $(DESTDIR)$(APPDIR)/pyvenv.cfg; \
	fi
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
