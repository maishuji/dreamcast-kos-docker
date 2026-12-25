"""Behavioral contracts for pure plans and the shared Docker execution boundary."""

from dataclasses import FrozenInstanceError, replace
import importlib.util
from pathlib import Path
import shlex
import unittest
from unittest.mock import patch

import click

from dcdocker import builds, defaults, docker, sources

HELPER_PATH = Path(__file__).parents[1] / "src/dcdocker/assets/kos-ready/source_build.py"
HELPER_SPEC = importlib.util.spec_from_file_location("source_build_origins", HELPER_PATH)
HELPER = importlib.util.module_from_spec(HELPER_SPEC)
HELPER_SPEC.loader.exec_module(HELPER)


class BuildPlanTests(unittest.TestCase):
    """Keep plans usable before sources or build contexts exist."""

    def setUp(self):
        for boundary in ("builtins.input", "subprocess.run", "requests.get", "pathlib.Path.open"):
            self.enterContext(
                patch(boundary, side_effect=AssertionError("Planning has side effects"))
            )

    def test_toolchain_commands_preserve_defaults_and_custom_profiles(self):
        """Compare the complete command for normal and GDB builds."""
        source = Path("/not checked out/local kos")
        for gdb in (False, True):
            for profile in (defaults.DEFAULT_DC_CHAIN_PROFILE, "custom"):
                with self.subTest(gdb=gdb, profile=profile):
                    spec = builds.ToolchainBuild("test", profile, gdb)
                    plan = builds.plan_toolchain(spec, source)
                    image = f"test/dc-chain{'-gdb' if gdb else ''}:{profile}"
                    self.assertEqual(plan.image, image)
                    self.assertEqual(plan.command, (
                        "docker", "build", "--build-arg", f"profile={profile}",
                        "--build-arg", "makejobs=4", "--build-arg", f"include_gdb={int(gdb)}",
                        "-t", image, "-f", str(source / defaults.TOOLCHAIN_DOCKERFILE), str(source),
                    ))

    def test_full_image_snapshot_names_and_arguments(self):
        """Preserve legacy tag shapes for all combinations of snapshot selections."""
        for gdb in (False, True):
            for kos in ("master", "01MAR25"):
                for ports in ("master", "02MAR25"):
                    for gldc in ("master", "release/03MAR25"):
                        with self.subTest(gdb=gdb, kos=kos, ports=ports, gldc=gldc):
                            spec = builds.FullImageBuild("test", "16.2.0", kos, ports, gldc, gdb)
                            plan = builds.plan_full_image(spec, Path("/context with spaces"))
                            tag = "16.2.0-" + ("gdb-" if gdb else "")
                            tag += "latest" if kos == "master" else "01mar25"
                            tag += "" if ports == "master" else "-kp02mar25"
                            tag += "" if gldc == "master" else "-gl03mar25"
                            self.assertEqual(plan.image, f"test/dc-kos-image:{tag}")
                            self.assertEqual(plan.command, (
                                "docker", "build", "--build-arg",
                                f"base_image=maishuji/dc-chain{'-gdb' if gdb else ''}:16.2.0",
                                "--build-arg", f"snapshot_kos={kos}",
                                "--build-arg", f"snapshot_kosports={ports}",
                                "--build-arg", f"snapshot_gldc={gldc}",
                                "--build-arg",
                                f"kos_origin={'original' if kos == 'master' else 'fork'}",
                                "--build-arg",
                                f"kosports_origin={'original' if ports == 'master' else 'fork'}",
                                "--build-arg",
                                f"gldc_origin={'original' if gldc == 'master' else 'fork'}",
                                "-t", plan.image, "/context with spaces",
                            ))

    def test_auto_origin_sends_master_and_releases_to_the_original(self):
        """`auto` sends master and vX.Y.Z to the original, everything else to the fork."""
        cases = {"master": "original", "v2.2.2": "original", "v10.0.1": "original",
                 "25DEC26": "fork", "release/25DEC26": "fork", "fix/branch": "fork",
                 "a" * 40: "fork", "v2.2": "fork", "release/v2.2.2": "fork"}
        for ref, origin in cases.items():
            with self.subTest(ref=ref):
                self.assertEqual(sources.resolve_origin(ref), origin)
                self.assertEqual(sources.resolve_origin(ref, "fork"), "fork")
                self.assertEqual(sources.resolve_origin(ref, "original"), "original")
                self.assertEqual(HELPER.resolve_repository("kos", ref, "auto"),
                                 defaults.REPOSITORIES["kos"][origin])
        with self.assertRaises(click.BadParameter):
            sources.resolve_origin("master", "upstream")
        with self.assertRaises(ValueError):
            HELPER.resolve_repository("kos", "master", "upstream")

    def test_image_side_repository_table_matches_defaults(self):
        """The table inside the image cannot drift from dcdocker.defaults."""
        self.assertEqual(HELPER.REPOSITORIES, defaults.REPOSITORIES)
        self.assertEqual(HELPER.RELEASE_TAG.pattern, sources.RELEASE_TAG.pattern)

    def test_release_refs_get_readable_tags_and_other_tags_are_unchanged(self):
        """Releases get readable tags; existing digests stay the same (PRD O5)."""
        release = builds.FullImageBuild("test", "16.2.0", "v2.2.2", "v2.2.2", "master")
        self.assertEqual(builds.plan_full_image(release, Path("/c")).image,
                         "test/dc-kos-image:16.2.0-v2.2.2-kpv2.2.2")
        branch = builds.FullImageBuild("test", "16.2.0", "master", "feature/My-Branch", "master")
        self.assertEqual(builds.full_image_tag(branch),
                         "16.2.0-latest-kpfeature-my-branch-rc3f799196d8d")
        # An explicit origin equal to the auto result changes nothing.
        same = replace(branch, kos_origin="original", kos_ports_origin="fork")
        self.assertEqual(builds.full_image_tag(same), builds.full_image_tag(branch))

    def test_explicit_origin_changes_the_tag_and_build_arguments(self):
        """An origin other than the auto result never reuses the auto tag."""
        auto = builds.FullImageBuild("test", "16.2.0")
        fork = replace(auto, kos_origin="fork")
        self.assertEqual(builds.full_image_tag(auto), "16.2.0-latest")
        self.assertRegex(builds.full_image_tag(fork), r"^16\.2\.0-latest-r[0-9a-f]{12}$")
        self.assertIn("kos_origin=fork", builds.plan_full_image(fork, Path("/c")).command)
        # The digest covers resolved origins: the same repositories give the same tag.
        self.assertEqual(builds.full_image_tag(replace(fork, kos_ports_origin="original")),
                         builds.full_image_tag(fork))
        self.assertNotEqual(builds.full_image_tag(replace(fork, gldc_origin="fork")),
                            builds.full_image_tag(fork))
        self.assertEqual(fork.repositories()["kos"], defaults.REPOSITORIES["kos"]["fork"])
        with self.assertRaisesRegex(click.BadParameter, "must be one of"):
            builds.plan_full_image(replace(auto, gldc_origin="elsewhere"), Path("/c"))

    def test_specs_and_plans_are_immutable(self):
        """A preview cannot silently mutate subsequent execution inputs."""
        spec = builds.ToolchainBuild("test")
        plan = builds.plan_toolchain(spec, Path("/sources"))
        with self.assertRaises(FrozenInstanceError):
            spec.profile = "different"
        with self.assertRaises(FrozenInstanceError):
            plan.image = "different"
        self.assertIsInstance(plan.command, tuple)


class DockerExecutionTests(unittest.TestCase):
    """Display quoting must never become a shell execution step."""

    def test_literal_arguments_survive_display_and_execution(self):
        """Spaces, quotes, dollars, and backticks stay in single argument values."""
        ref = "feature/literal '$HOME' `text`; echo example"
        command = docker.build_command("test/image:tag", Path("/context with 'quotes'"),
                                       (("snapshot_kosports", ref),))
        plan = builds.BuildPlan("test/image:tag", command)
        self.assertEqual(shlex.split(docker.display_command(plan.command)), list(plan.command))
        with patch.object(docker.subprocess, "run") as run:
            docker.execute_build(plan.command)
        run.assert_called_once_with(list(plan.command), check=True, shell=False)
        self.assertIn(f"snapshot_kosports={ref}", run.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
