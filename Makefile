UV ?= uv

.PHONY: gui lint ruff test test-package create-env create-dev-env

gui:
	$(UV) run --locked --no-dev dcdocker gui

lint: ruff
	$(UV) run --locked python -m pylint src/dcdocker src/dcdocker/assets/kos-ready/source_build.py build_dc_toolchain_image.py build_dc_kos_full_image.py tests

ruff:
	$(UV) run --locked ruff check src/dcdocker src/dcdocker/assets/kos-ready/source_build.py build_dc_toolchain_image.py build_dc_kos_full_image.py tests

test:
	$(UV) run --locked python -m unittest discover -s tests -v

test-package:
	DCDOCKER_TEST_PACKAGES=1 $(UV) run --locked python -m unittest discover -s tests -p test_package_install.py -v

create-env:
	$(UV) sync --locked --no-dev

create-dev-env:
	$(UV) sync --locked
