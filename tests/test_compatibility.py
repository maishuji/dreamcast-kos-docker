"""KOS / kos-ports compatibility warning (PRD C1), with the network mocked."""

# Test method names describe their behavior.
# pylint: disable=missing-function-docstring

from unittest.mock import Mock, patch
import unittest

import click
from click.testing import CliRunner
import requests

from dcdocker import builds, cli, defaults, service, sources


def page(status=200, text=""):
    """A raw.githubusercontent.com response."""
    return Mock(status_code=status, text=text)


class RawFileTests(unittest.TestCase):
    """Files are read from the resolved repository without the rate-limited API."""

    def test_raw_url_and_status_handling(self):
        with patch.object(sources.requests, "get", return_value=page(text="x")) as get:
            self.assertEqual(sources.raw_file(defaults.REPOSITORIES["kos_ports"]["fork"],
                                              "25DEC26", "libGL/recipe.mk"), "x")
        get.assert_called_once_with(
            "https://raw.githubusercontent.com/maishuji/kos-ports/25DEC26/libGL/recipe.mk",
            timeout=defaults.COMPATIBILITY_TIMEOUT)
        with patch.object(sources.requests, "get", return_value=page(404)):
            self.assertIsNone(sources.raw_file("https://github.com/a/b.git", "m", "f"))
        for failure in (page(500), requests.ConnectionError("offline")):
            with self.subTest(failure=failure), patch.object(
                    sources.requests, "get", side_effect=[failure]), \
                    self.assertRaises(click.ClickException):
                sources.raw_file("https://github.com/a/b.git", "m", "f")

    def test_sysroot_is_read_from_either_environ_base(self):
        cases = (([page(text="export KOS_SYSROOT=x")], True),
                 ([page(404), page(text="export KOS_BASE=x")], False))
        for pages, expected in cases:
            with self.subTest(expected=expected), patch.object(
                    sources.requests, "get", side_effect=pages):
                self.assertIs(sources.kos_has_sysroot("https://github.com/a/b.git", "r"),
                              expected)
        with patch.object(sources.requests, "get", side_effect=[page(404), page(404)]), \
                self.assertRaisesRegex(click.ClickException, "no environ_base.sh"):
            sources.kos_has_sysroot("https://github.com/a/b.git", "r")

    def test_ports_layout_is_detected(self):
        with patch.object(sources.requests, "get", side_effect=[page(text="recipe")]):
            self.assertTrue(sources.ports_use_recipes("https://github.com/a/b", "r"))
        with patch.object(sources.requests, "get", side_effect=[page(404), page(text="mk")]):
            self.assertFalse(sources.ports_use_recipes("https://github.com/a/b", "r"))
        with patch.object(sources.requests, "get", side_effect=[page(404), page(404)]), \
                self.assertRaisesRegex(click.ClickException, "no libGL port"):
            sources.ports_use_recipes("https://github.com/a/b", "r")


class CheckTests(unittest.TestCase):
    """The check warns, reports when it cannot run, and never raises."""

    def check(self, recipes, sysroot, spec=None):
        spec = spec or builds.FullImageBuild("t", kos_ref="v2.2.2", kos_ports_ref="25DEC26")
        with (patch.object(sources, "ports_use_recipes", side_effect=[recipes]) as ports,
              patch.object(sources, "kos_has_sysroot", side_effect=[sysroot]) as kos):
            return builds.check_compatibility(spec), ports, kos

    def test_outcomes(self):
        result, ports, kos = self.check(True, False)
        self.assertEqual(result.status, "warning")
        self.assertIn("kos-ports 25DEC26 uses recipe.mk ports", result.message)
        self.assertIn("KOS v2.2.2 has no KOS_SYSROOT", result.message)
        # Each source is read from the repository its ref resolves to.
        ports.assert_called_once_with(defaults.REPOSITORIES["kos_ports"]["fork"], "25DEC26")
        kos.assert_called_once_with(defaults.REPOSITORIES["kos"]["original"], "v2.2.2")
        self.assertEqual(self.check(True, True)[0].status, "ok")
        result, _ports, kos = self.check(False, None)
        self.assertEqual(result.status, "ok")
        kos.assert_not_called()
        failure = click.ClickException("could not read libGL/recipe.mk (HTTP 500)")
        result = self.check(failure, None)[0]
        self.assertEqual(result.status, "unknown")
        self.assertIn("HTTP 500", result.message)

    def test_service_and_cli_report_the_check(self):
        warning = builds.Compatibility("warning", "needs KallistiOS v2.2.3")
        payload = {"build_type": "kos-image", "namespace": "t", "kos_ref": "v2.2.2",
                   "kos_ports_ref": "25DEC26"}
        with patch.object(builds, "check_compatibility", return_value=warning):
            self.assertEqual(service.check_compatibility(payload),
                             {"status": "warning", "message": "needs KallistiOS v2.2.3"})
            with patch.object(cli.docker, "execute_build") as execute:
                result = CliRunner().invoke(cli.main, [
                    "build", "kos-image", "-u", "t", "--kos-ref", "v2.2.2",
                    "--kos-ports-ref", "25DEC26", "--gldc-ref", "master", "--non-interactive"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Warning: needs KallistiOS v2.2.3", result.output)
        execute.assert_called_once()  # It informs; it never blocks the build.
        with self.assertRaises(service.ServiceInputError):
            service.check_compatibility({**payload, "kos_origin": "elsewhere"})

    def test_dry_run_stays_offline(self):
        with patch.object(builds, "check_compatibility",
                          side_effect=AssertionError("network in dry run")):
            result = CliRunner().invoke(cli.main, [
                "build", "kos-image", "-u", "t", "--kos-ref", "v2.2.2",
                "--kos-ports-ref", "25DEC26", "--gldc-ref", "master", "--dry-run"])
        self.assertEqual(result.exit_code, 0, result.output)


if __name__ == "__main__":
    unittest.main()
