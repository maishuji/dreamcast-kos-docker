"""Toolkit-neutral desktop logic; runs without Qt (ADR-0001)."""

# pylint: disable=missing-function-docstring

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dcdocker import service
from dcdocker.desktop import app, controller


class PayloadTests(unittest.TestCase):
    """The desktop form sends the same requests as the browser GUI."""
    def test_toolchain_payload_keeps_only_toolchain_fields(self):
        state = controller.FormState(namespace=" me ", kos_path=" /srv/kos ", kos_ref="v2.1",
                                     base_image="ignored")
        self.assertEqual(controller.payload(state), {
            "build_type": "dc-chain", "namespace": "me", "profile": "16.2.0",
            "gdb": False, "kos_path": "/srv/kos"})

    def test_full_image_payload_omits_empty_values(self):
        state = controller.FormState(build_type="kos-image", namespace="me", gdb=True,
                                     kos_ref="v2.1", gldc_ref="", kos_path="/ignored")
        self.assertEqual(controller.payload(state), {
            "build_type": "kos-image", "namespace": "me", "profile": "16.2.0",
            "gdb": True, "kos_ref": "v2.1", "kos_ports_ref": "master"})

    def test_visible_fields_follow_build_type(self):
        self.assertIn("kos_path", controller.visible_fields("dc-chain"))
        self.assertNotIn("kos_ref", controller.visible_fields("dc-chain"))
        self.assertIn("base_image", controller.visible_fields("kos-image"))
        self.assertNotIn("kos_path", controller.visible_fields("kos-image"))


class PreviewAndDiscoveryTests(unittest.TestCase):
    """Preview is offline; discovery delegates to the service layer."""
    def test_preview_plans_without_external_commands(self):
        with patch("subprocess.run") as run, patch("subprocess.Popen") as popen:
            result = controller.preview(controller.FormState(namespace="me"))
        run.assert_not_called()
        popen.assert_not_called()
        self.assertEqual(result.image, "me/dc-chain:16.2.0")
        self.assertIn("docker build", result.command)
        self.assertIn("Docker command", result.as_text())

    def test_preview_reports_invalid_input(self):
        with self.assertRaises(service.ServiceInputError):
            controller.preview(controller.FormState(namespace=""))

    def test_discover_profiles_uses_local_path_only_for_toolchains(self):
        with patch.object(service, "discover_profiles",
                          return_value=[{"name": "16.2.0"}]) as discover:
            found = controller.discover_profiles(controller.FormState(kos_path="/srv/kos"))
            controller.discover_profiles(controller.FormState(build_type="kos-image",
                                                              kos_path="/srv/kos"))
        self.assertEqual(found, controller.Discovery(["16.2.0"]))
        self.assertEqual(discover.call_args_list[0].kwargs["kos_path"], "/srv/kos")
        self.assertIsNone(discover.call_args_list[1].kwargs["kos_path"])

    def test_discover_refs_labels_kind_and_keeps_ref(self):
        with patch.object(service, "discover_snapshots", return_value=[
                {"source": "kos", "kind": "tag", "ref": "v2.1.0"}]):
            self.assertEqual(controller.discover_refs("kos").choices,
                             [("v2.1.0 (tag)", "v2.1.0")])

    def test_discover_bypasses_the_cache_so_new_tags_appear(self):
        with (patch.object(service, "discover_snapshots", return_value=[]) as refs,
              patch.object(service, "discover_profiles", return_value=[]) as profiles):
            self.assertEqual(controller.discover_refs("kos").offline, "")
            controller.discover_profiles(controller.FormState())
        refs.assert_called_once_with("kos", refresh=True)
        self.assertTrue(profiles.call_args.kwargs["refresh"])

    def test_offline_discovery_falls_back_to_the_fresh_cache(self):
        def discover(_source, refresh):
            if refresh:
                raise service.ServiceInputError("Could not fetch KallistiOS refs.")
            return [{"source": "kos", "kind": "tag", "ref": "20DEC26"}]

        with patch.object(service, "discover_snapshots", side_effect=discover):
            found = controller.discover_refs("kos")
        self.assertEqual(found.choices, [("20DEC26 (tag)", "20DEC26")])
        self.assertIn("Could not fetch", found.offline)

    def test_offline_without_cache_reports_the_live_error(self):
        errors = iter([service.ServiceInputError("live failed"),
                       service.ServiceInputError("cache refetch failed")])

        def discover(_source, refresh):  # pylint: disable=unused-argument
            raise next(errors)

        with patch.object(service, "discover_snapshots", side_effect=discover):
            with self.assertRaisesRegex(service.ServiceInputError, "live failed"):
                controller.discover_refs("kos")


class SettingsTests(unittest.TestCase):
    """The form is remembered between sessions (PRD F12)."""
    def test_round_trip(self):
        state = controller.FormState(build_type="kos-image", namespace="me", gdb=True,
                                     gldc_ref="release/1")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sub" / "desktop.json"
            self.assertTrue(controller.save_settings(state, path))
            self.assertEqual(controller.load_settings(path), state)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["version"], 1)

    def test_missing_corrupt_or_wrong_types_fall_back_to_defaults(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "desktop.json"
            self.assertEqual(controller.load_settings(path), controller.FormState())
            path.write_text("{oops", encoding="utf-8")
            self.assertEqual(controller.load_settings(path), controller.FormState())
            path.write_text(json.dumps({"form": {"gdb": "yes", "namespace": 3,
                                                 "build_type": "bogus", "profile": "15"}}),
                            encoding="utf-8")
            loaded = controller.load_settings(path)
        self.assertEqual(loaded, controller.FormState(profile="15"))

    def test_default_path_follows_xdg_config_home(self):
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": "/tmp/cfg"}):
            self.assertEqual(controller.config_path(), Path("/tmp/cfg/dcdocker/desktop.json"))
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": "relative"}):
            self.assertTrue(controller.config_path().is_absolute())


class IsolationTests(unittest.TestCase):
    """The CLI never loads Qt (PRD N1); the app explains a missing extra."""
    def test_cli_and_controller_do_not_import_qt(self):
        code = ("import sys, dcdocker.cli, dcdocker.desktop.controller; "
                "print(any(name.startswith('PySide6') for name in sys.modules))")
        result = subprocess.run([sys.executable, "-c", code], capture_output=True,
                                text=True, check=True)
        self.assertEqual(result.stdout.strip(), "False")

    def test_check_reports_missing_pyside(self):
        with (patch.dict(sys.modules, {"PySide6": None, "PySide6.QtCore": None,
                                       "PySide6.QtWidgets": None}),
              patch("sys.stderr") as stderr):
            self.assertEqual(app.main(["dcdocker-desktop", "--check"]), 1)
        written = "".join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn("PySide6 cannot be imported", written)

    def test_missing_extra_prints_install_hint(self):
        with (patch.dict(sys.modules, {"PySide6": None, "PySide6.QtWidgets": None}),
              patch("sys.stderr") as stderr):
            self.assertEqual(app.main([]), 2)
        written = "".join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn("desktop", written)


if __name__ == "__main__":
    unittest.main()
