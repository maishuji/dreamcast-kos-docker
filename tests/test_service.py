"""Structured service contracts for future GUI clients."""
# pylint: disable=missing-function-docstring

from pathlib import Path
import json
import unittest
from unittest.mock import patch

from dcdocker import builds, service


class ServicePlanTests(unittest.TestCase):
    """Plans are JSON-safe views over the existing pure build planners."""

    def test_toolchain_plan_matches_shared_builder(self):
        payload = {
            "build_type": "dc-chain",
            "namespace": "test",
            "profile": "custom",
            "gdb": True,
            "kos_path": "/tmp/local kos",
        }
        result = service.plan_build(payload)
        expected = builds.plan_toolchain(
            builds.ToolchainBuild("test", "custom", True), Path("/tmp/local kos")
        )
        self.assertEqual(result["plan"]["image"], expected.image)
        self.assertEqual(result["plan"]["command"], list(expected.command))
        self.assertEqual(result["source"], {
            "mode": "local", "path": "/tmp/local kos", "requested_ref": None,
        })
        json.dumps(result)

    def test_full_image_plan_matches_shared_builder(self):
        payload = {
            "build_type": "kos-image",
            "namespace": "test",
            "profile": "16.2.0",
            "kos_ref": "master",
            "kos_ports_ref": "01MAR25",
            "gldc_ref": "release/02MAR25",
            "gdb": False,
        }
        result = service.plan_build(payload)
        expected = builds.plan_full_image(
            builds.FullImageBuild("test", "16.2.0", "master", "01MAR25",
                                  "release/02MAR25"),
            Path("<packaged-context>"),
        )
        self.assertEqual(result["plan"]["image"], expected.image)
        self.assertEqual(result["plan"]["command"], list(expected.command))
        self.assertEqual(result["base_image"], "maishuji/dc-chain:16.2.0")
        self.assertEqual(result["sources"]["kos"], {
            "ref": "master", "origin": "original",
            "repository": "https://github.com/KallistiOS/KallistiOS.git"})
        self.assertEqual(result["sources"]["kos_ports"]["origin"], "fork")
        forked = service.plan_build({**payload, "kos_origin": "fork"})
        self.assertEqual(forked["sources"]["kos"]["origin"], "fork")
        self.assertIn("kos_origin=fork", forked["plan"]["command"])
        with self.assertRaises(service.ServiceInputError):
            service.plan_build({**payload, "gldc_origin": "github"})
        json.dumps(result)

    def test_preview_has_no_external_operations(self):
        with patch("dcdocker.service.builds.plan_toolchain") as planner:
            planner.return_value = builds.BuildPlan("test/image:tag", ("docker", "build"))
            result = service.plan_build({"build_type": "dc-chain", "namespace": "test"})
        planner.assert_called_once()
        self.assertEqual(result["plan"]["display_command"], "docker build")

    def test_invalid_requests_use_client_error(self):
        for payload in ({}, {"build_type": "unknown", "namespace": "test"},
                        {"build_type": "dc-chain", "namespace": "test", "gdb": "yes"}):
            with self.subTest(payload=payload), self.assertRaises(service.ServiceInputError):
                service.plan_build(payload)


class ServiceDiscoveryTests(unittest.TestCase):
    """Discovery results are typed and do not expose menu formatting."""

    def test_profiles_are_named_entries(self):
        with patch("dcdocker.service.sources.fetch_toolchain_profiles",
                   return_value=["16.2.0", "stable"]) as fetch:
            result = service.discover_profiles(refresh=True)
        self.assertEqual(result, [{"name": "16.2.0"}, {"name": "stable"}])
        fetch.assert_called_once_with(None, True)

    def test_snapshots_preserve_kind_and_source(self):
        errors = {"releases": "Could not fetch KallistiOS releases refs.", "snapshots": None}
        with patch("dcdocker.service.sources.discover_entries", return_value=(
                [("branch", "master"), ("tag", "01MAR25")], errors)) as fetch:
            result = service.discover_snapshots("KOS", year=2025)
        self.assertEqual(result, {"entries": [
            {"source": "kos", "kind": "branch", "ref": "master", "origin": "original"},
            {"source": "kos", "kind": "tag", "ref": "01MAR25", "origin": "fork"},
        ], "errors": errors})
        fetch.assert_called_once_with("kos", 2025, use_cache=True, refresh=False)

    def test_conflicting_profile_sources_fail_before_discovery(self):
        with patch("dcdocker.service.sources.fetch_toolchain_profiles") as fetch:
            with self.assertRaises(service.ServiceInputError):
                service.discover_profiles(kos_path="/tmp/kos", kos_ref="master")
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
