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

from dcdocker import service, sources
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

    def test_kos_image_preview_names_each_source_repository(self):
        result = controller.preview(controller.FormState(
            build_type=controller.FULL_IMAGE, namespace="me", kos_ref="v2.2.2",
            kos_ports_ref="25DEC26"))
        text = result.as_text()
        self.assertIn("KOS: v2.2.2 from https://github.com/KallistiOS/KallistiOS.git", text)
        self.assertIn("kos-ports: 25DEC26 from https://github.com/maishuji/kos-ports", text)
        self.assertIn("GLdc: master from https://gitlab.com/simulant/GLdc.git", text)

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
        self.assertIsNone(discover.call_args_list[1].kwargs.get("kos_path"))

    def test_discover_refs_labels_kind_and_keeps_ref(self):
        entries = [{"source": "kos", "kind": kind, "ref": ref, "origin": origin}
                   for kind, ref, origin in (("branch", "master", "original"),
                                             ("release", "v2.2.2", "original"),
                                             ("tag", "25DEC26", "fork"))]
        with patch.object(service, "discover_snapshots", return_value={
                "entries": entries, "errors": {"releases": None, "snapshots": None}}):
            found = controller.discover_refs("kos")
        self.assertEqual(found.choices, [
            ("master (original)", "master"),
            ("Original releases", None), ("v2.2.2 (release)", "v2.2.2"),
            ("Fork snapshots", None), ("25DEC26 (snapshot)", "25DEC26")])
        self.assertEqual(found.count, 3)

    def test_discover_bypasses_the_cache_so_new_tags_appear(self):
        with (patch.object(service, "discover_snapshots", return_value={
                "entries": [], "errors": {"releases": None, "snapshots": None}}) as refs,
              patch.object(service, "discover_profiles", return_value=[]) as profiles):
            self.assertEqual(controller.discover_refs("kos").offline, "")
            controller.discover_profiles(controller.FormState())
        refs.assert_called_once_with("kos", refresh=True)
        self.assertTrue(profiles.call_args.kwargs["refresh"])

    def test_offline_discovery_falls_back_to_the_fresh_cache(self):
        with (patch.object(service, "discover_snapshots",
                           side_effect=service.ServiceInputError("Could not fetch refs.")) as live,
              patch.object(sources, "cached_snapshot_entries",
                           return_value=[("branch", "master"), ("tag", "20DEC26")]) as cached):
            found = controller.discover_refs("kos")
        self.assertEqual(found.choices, [("master (original)", "master"),
                                         ("Fork snapshots", None),
                                         ("20DEC26 (snapshot)", "20DEC26")])
        self.assertIn("Could not fetch", found.offline)
        live.assert_called_once()  # the fallback never refetches
        cached.assert_called_once_with("kos")

    def test_a_failed_group_is_filled_from_its_cache(self):
        live = {"entries": [{"source": "kos", "kind": "branch", "ref": "master",
                             "origin": "original"},
                            {"source": "kos", "kind": "tag", "ref": "25DEC26", "origin": "fork"}],
                "errors": {"releases": "Could not fetch KallistiOS releases refs.",
                           "snapshots": None}}
        with (patch.object(service, "discover_snapshots", return_value=live),
              patch.object(sources, "cached_group_entries",
                           return_value=[("release", "v2.2.2")]) as cached):
            found = controller.discover_refs("kos")
        cached.assert_called_once_with("kos", "releases")
        self.assertEqual([value for _label, value in found.choices],
                         ["master", None, "v2.2.2", None, "25DEC26"])
        self.assertTrue(found.offline.startswith("Original releases: Could not fetch"))

    def test_offline_without_cache_reports_the_live_error(self):
        with (patch.object(service, "discover_snapshots",
                           side_effect=service.ServiceInputError("live failed")),
              patch.object(sources, "cached_snapshot_entries", return_value=[])):
            with self.assertRaisesRegex(service.ServiceInputError, "live failed"):
                controller.discover_refs("kos")

    def test_offline_profiles_use_the_cached_catalog(self):
        with (patch.object(service, "discover_profiles",
                           side_effect=service.ServiceInputError("timed out")),
              patch.object(sources, "cached_toolchain_profiles", return_value=["16.2.0"])):
            found = controller.discover_profiles(controller.FormState())
        self.assertEqual(found, controller.Discovery(["16.2.0"], "timed out"))

    def test_local_profile_errors_have_no_cache_fallback(self):
        with (patch.object(service, "discover_profiles",
                           side_effect=service.ServiceInputError("no such checkout")),
              patch.object(sources, "cached_toolchain_profiles") as cached):
            with self.assertRaisesRegex(service.ServiceInputError, "no such checkout"):
                controller.discover_profiles(controller.FormState(kos_path="/srv/kos"))
        cached.assert_not_called()


class HistorySettingsTests(unittest.TestCase):
    """Use these settings: a past build back in the form (PRD F11)."""

    HEADER = {"input namespace": "me", "input gdb": "True", "input kos_ref": "25DEC26",
              "input kos_ports_ref": "25DEC26", "input gldc_ref": "release/25DEC26",
              "input base_image": "None", "input profile": "16.2.0", "image": "me/x:1"}

    def test_record_inputs_win_over_the_log_header(self):
        record = {"inputs": {"kos_ref": "master"}}
        self.assertEqual(controller.history_inputs(record, self.HEADER), {"kos_ref": "master"})

    def test_log_header_is_read_for_older_records(self):
        inputs = controller.history_inputs({"inputs": {}}, self.HEADER)
        self.assertEqual(inputs["gdb"], True)
        self.assertIsNone(inputs["base_image"])
        self.assertNotIn("image", inputs)
        fresh = controller.history_inputs({}, {"kos source": "<fresh-kos>", "kos ref": "None"})
        self.assertEqual(fresh, {"kos_path": None, "kos_ref": None})
        local = controller.history_inputs({}, {"kos source": "/srv/kos"})
        self.assertEqual(local, {"kos_path": "/srv/kos"})

    def test_full_image_settings_fill_only_its_fields(self):
        current = controller.FormState(kos_path="/keep", base_image="old/base:1",
                                       namespace="other")
        state = controller.form_from_history({"build_type": "kos-image"}, current, self.HEADER)
        self.assertEqual(state, controller.FormState(
            build_type="kos-image", namespace="me", gdb=True, profile="16.2.0",
            kos_path="/keep", kos_ref="25DEC26", kos_ports_ref="25DEC26",
            gldc_ref="release/25DEC26", base_image=""))

    def test_toolchain_settings_and_bad_values(self):
        record = {"build_type": "dc-chain",
                  "inputs": {"namespace": 5, "gdb": "yes", "kos_path": "/srv/kos",
                             "kos_ref": None, "profile": "15.1.0"}}
        current = controller.FormState(build_type="kos-image", namespace="me", gdb=True)
        state = controller.form_from_history(record, current)
        self.assertEqual((state.build_type, state.namespace, state.gdb, state.kos_path,
                          state.profile), ("dc-chain", "me", True, "/srv/kos", "15.1.0"))

    def test_settings_the_form_cannot_repeat_are_listed(self):
        record = {"build_type": "kos-image", "inputs": {
            "image_tag": "custom", "kos_origin": "fork", "kos_ports_origin": "auto",
            "gldc_origin": None, "kos_ref": "master"}}
        self.assertEqual(controller.unapplied_inputs(record), ["image_tag=custom",
                                                               "kos_origin=fork"])
        toolchain = {"build_type": "dc-chain", "inputs": {"kos_ref": "v2.2.1"}}
        self.assertEqual(controller.unapplied_inputs(toolchain), ["kos_ref=v2.2.1"])
        self.assertEqual(controller.unapplied_inputs({"inputs": {"image_tag": None}}), [])

    def test_unknown_builds_have_no_settings(self):
        current = controller.FormState()
        self.assertIsNone(controller.form_from_history({"build_type": "x"}, current,
                                                       self.HEADER))
        self.assertIsNone(controller.form_from_history({"build_type": "kos-image"}, current))
        self.assertIsNone(controller.form_from_history("bad", current))
        unusable = {"build_type": "dc-chain", "inputs": {"namespace": 5, "gdb": "yes"}}
        self.assertIsNone(controller.form_from_history(unusable, current))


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

    def test_sources_tab_preferences_round_trip_and_validate(self):
        preferences = controller.Preferences(sources_splitter=(200, 210, 220),
                                             history_splitter=(150, 400), commit_count=50)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "desktop.json"
            controller.save_settings(controller.FormState(), path, preferences)
            loaded = controller.load_preferences(path)
            self.assertEqual((loaded.sources_splitter, loaded.history_splitter,
                              loaded.commit_count), ((200, 210, 220), (150, 400), 50))
            for count, splitter in ((40, [1, 2]), (True, "x"), (50.0, [1, 2, -3])):
                path.write_text(json.dumps({"commit_count": count,
                                            "window": {"sources_splitter": splitter}}),
                                encoding="utf-8")
                loaded = controller.load_preferences(path)
                self.assertEqual((loaded.sources_splitter, loaded.commit_count), ((), 25))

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
