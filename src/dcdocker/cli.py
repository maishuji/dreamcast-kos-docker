"""Installed and legacy Click commands backed by the shared build implementation."""

from dataclasses import replace
import importlib.util
import os
from pathlib import Path

import click
from click.core import ParameterSource
from click.shell_completion import CompletionItem

from dcdocker import builds, defaults, docker, sources, validation


class ProfilePrefixType(click.ParamType):
    """Complete profiles from local sources or the fresh remote cache only."""

    name = "prefix"

    def shell_complete(self, ctx, param, incomplete):  # pylint: disable=unused-argument
        try:
            kos_path = ctx.params.get("kos_path")
            if kos_path is not None:
                values = sources.list_toolchain_profiles(Path(kos_path))
            else:
                values = sources.cached_toolchain_profiles(ctx.params.get("kos_ref")) or []
        except (OSError, click.ClickException):
            return []
        return [CompletionItem(value) for value in values if value.startswith(incomplete)]


class SnapshotPrefixType(click.ParamType):
    """Complete snapshot refs from the fresh cache without network access."""

    name = "prefix"

    def shell_complete(self, ctx, param, incomplete):  # pylint: disable=unused-argument
        source = ctx.params.get("source")
        year = ctx.params.get("year")
        entries = sources.cached_snapshot_entries(source.lower() if source else source, year)
        return [CompletionItem(ref) for _, ref in entries if ref.startswith(incomplete)]


class SnapshotRefType(click.ParamType):
    """Complete a build source ref from its matching fresh cached catalog."""

    name = "ref"

    def __init__(self, source):
        super().__init__()
        self.source = source

    def shell_complete(self, ctx, param, incomplete):  # pylint: disable=unused-argument
        entries = sources.cached_snapshot_entries(self.source)
        return [CompletionItem(ref) for _, ref in entries if ref.startswith(incomplete)]


def prompt_choice(prompt, choices):
    """Util function to prompt user for selection from a list of options.

    Args:
        prompt (str): Message to display to the user.
        choices (<str>[]): List of choices to present to the user.

    Returns:
        str: Selected choice from the list.
    """
    if not choices:
        raise click.ClickException(
            f"No matching choices available: {prompt.strip()} "
            "Try another selection or check the source repository."
        )
    print(prompt)
    for i, choice in enumerate(choices, 1):
        print(f"{i}. {choice}")

    while True:
        try:
            selection = int(input(f"Select an option (1-{len(choices)}): "))
            if 1 <= selection <= len(choices):
                return choices[selection - 1]
            print("Invalid selection. Please try again.")
        except ValueError:
            print("Invalid input. Please enter a number.")


MASTER_CHOICE = "master (original repository, moving branch)"
RELEASES_CHOICE = "original releases"


def discovered(source):
    """Fetch every group of a source live; warn about a failed group (PRD R5)."""
    entries, errors = sources.discover_entries(source)
    for group, message in errors.items():
        if message:
            click.echo(f"Warning: {group} unavailable, showing the rest. {message}", err=True)
    return entries


def choose_snapshot(source, entries):
    """Choose master, an original release, or a fork snapshot year, then a tag."""
    releases = [ref for kind, ref in entries if kind == "release"]
    snapshots = [ref for kind, ref in entries if kind == "tag"]
    choices = [MASTER_CHOICE, *([RELEASES_CHOICE] if releases else []),
               *(f"{year} fork snapshots" for year in sources.snapshot_years(snapshots))]
    group = prompt_choice(
        f"\nChoose {source} master, an original release, or a year of fork snapshots:",
        choices)
    if group == MASTER_CHOICE:
        return "master"
    if group == RELEASES_CHOICE:
        return prompt_choice(f"\nChoose a {source} release (original repository):", releases)
    year = group.split()[0]
    return prompt_choice(f"\nChoose a {source} snapshot (fork):",
                         sources.newest_refs(sources.filter_tags_by_year(snapshots, year)))


def choose_snapshot_kos():
    """Fetch the catalogs once, then select a KallistiOS ref."""
    return choose_snapshot("KOS", discovered("kos"))


def choose_snapshot_kosports():
    """Fetch the catalogs once, then select a kos-ports ref."""
    return choose_snapshot("kos-ports", discovered("kos-ports"))


def choose_snapshot_gldc():
    """Choose original master or a dated release branch of the GLdc fork."""
    refs = [ref for _kind, ref in discovered("gldc")]
    choice = prompt_choice(
        "\nChoose GLdc master (original repository) or a fork release branch:",
        [MASTER_CHOICE if ref == "master" else ref for ref in refs])
    return "master" if choice == MASTER_CHOICE else choice


@click.command()
@click.option("-u", "--namespace", "--username", "username",
              required=True, type=str, help="Namespace for the output image")
@click.option(
    "-p",
    "--profile",
    required=False,
    default=defaults.DEFAULT_DC_CHAIN_PROFILE,
    show_default=True,
    type=str,
    help="Dreamcast toolchain profile from the selected KallistiOS sources",
)
@click.option(
    "-g",
    "--gdb",
    "--use-gdb",
    "use_gdb",
    is_flag=True,
    default=False,
    help="Include GDB in the toolchain image",
)
@click.option(
    "--kos-path",
    type=click.Path(exists=True, file_okay=False, resolve_path=True, path_type=Path),
    help="Use this local KallistiOS checkout as-is instead of cloning fresh upstream sources.",
)
@click.option("--image-tag", help="Override the output image tag")
@click.option("--kos-ref", help="Remote KOS branch, tag or full commit; conflicts with --kos-path")
@click.option("--metadata-file", type=click.Path(path_type=Path, dir_okay=False),
              help="Write versioned build metadata to a new JSON file")
@click.option("--non-interactive", is_flag=True, help="Never read stdin")
@click.option("--dry-run", is_flag=True, help="Preview without Git, Docker or network access")
def toolchain_command(**options):
    """Build a toolchain from a fresh upstream checkout by default.

    Use --kos-path to build from existing local sources without fetching updates.
    """
    if options["kos_ref"] is not None:
        validation.source_ref(options["kos_ref"], "--kos-ref")
        if options["kos_path"] is not None:
            raise click.UsageError("--kos-path conflicts with --kos-ref")
    if (options["kos_path"] is not None and options["metadata_file"] is not None
            and options["metadata_file"].resolve().is_relative_to(options["kos_path"])):
        raise click.UsageError("--metadata-file must be outside the local KOS source directory")
    spec = builds.ToolchainBuild(options["username"], options["profile"], options["use_gdb"],
                                 image_tag=options["image_tag"])
    source = options["kos_path"] or Path("<fresh-kos>")
    plan = builds.plan_toolchain(spec, source)
    if options["dry_run"]:
        print(f"Output image: {plan.image}")
        print(f"Profile: {spec.profile}; GDB requested: {spec.gdb}")
        if options["kos_path"] is None:
            print("Source: fresh upstream checkout; commit unresolved; "
                  "<fresh-kos> is a placeholder.")
            if options["kos_ref"] is None:
                print(docker.display_command(
                    ("git", "clone", "--depth", "1", defaults.KOS_REPOSITORY, str(source))
                ))
            else:
                print(f"Requested ref: {options['kos_ref']} (not verified)")
                print(docker.display_command(("git", "init", str(source))))
                print(docker.display_command(("git", "-C", str(source), "remote", "add",
                                              "origin", defaults.KOS_REPOSITORY)))
                print(docker.display_command(("git", "-C", str(source), "fetch", "--depth",
                                              "1", "origin", options["kos_ref"])))
                print(docker.display_command(("git", "-C", str(source), "checkout",
                                              "--detach", "FETCH_HEAD")))
        else:
            print(f"Source: {source} (used as-is; revision not resolved)")
        print("Preview only; source capabilities and image availability have not been verified.")
        print("Optional makejobs/include_gdb arguments depend on checkout declarations "
              "at build time.")
        print(docker.display_command(plan.command))
        if options["metadata_file"] is not None:
            print(f"Metadata destination: {options['metadata_file']} (not written in preview)")
    else:
        builds.build_toolchain(spec, options["kos_path"], kos_ref=options["kos_ref"],
                               metadata_file=options["metadata_file"])


@click.command()
@click.option("-u", "--namespace", "--username", "username",
              required=True, type=str, help="Namespace for the output image")
@click.option(
    "-p",
    "--toolchain-tag",
    "--profile",
    "profile",
    required=False,
    type=str,
    default=defaults.DEFAULT_DC_CHAIN_PROFILE,
    show_default=True,
    help="Base toolchain image tag (must be available locally or in the registry)",
)
@click.option(
    "--kos-ports-ref",
    "--kos-ports-branch",
    "kos_ports_branch",
    type=SnapshotRefType("kos-ports"),
    default=None,
    help="kos-ports branch, tag or full commit instead of interactive selection.",
)
@click.option(
    "-g",
    "--gdb",
    is_flag=True,
    default=False,
    help="Build with GDB support",
)
@click.option(
    "--kos-ref",
    type=SnapshotRefType("kos"),
    help="KOS branch, tag or full commit; skip its discovery menu",
)
@click.option(
    "--gldc-ref",
    type=SnapshotRefType("gldc"),
    help="GLdc branch, tag or full commit; skip its discovery menu",
)
@click.option("--kos-origin", type=click.Choice(defaults.ORIGIN_CHOICES), default="auto",
              show_default=True,
              help="KOS repository: original, fork, or auto (master and vX.Y.Z releases "
                   "from the original, other refs from the fork)")
@click.option("--kos-ports-origin", type=click.Choice(defaults.ORIGIN_CHOICES), default="auto",
              show_default=True, help="kos-ports repository, as for --kos-origin")
@click.option("--gldc-origin", type=click.Choice(defaults.ORIGIN_CHOICES), default="auto",
              show_default=True, help="GLdc repository, as for --kos-origin")
@click.option("--base-image", help="Complete base reference, overriding the default base selection")
@click.option("--image-tag", help="Override the output image tag")
@click.option("--metadata-file", type=click.Path(path_type=Path, dir_okay=False),
              help="Write versioned build metadata to a new JSON file")
@click.option("--non-interactive", is_flag=True, help="Require all refs and build without stdin")
@click.option("--yes", is_flag=True, help="Skip final confirmation only")
@click.option("--dry-run", is_flag=True, help="Offline preview; requires all three source refs")
@click.pass_context
def full_image_command(ctx, **options):
    """Build a KOS development image with explicit refs or interactive selection."""
    if (options["base_image"] is not None
            and ctx.get_parameter_source("profile") != click.core.ParameterSource.DEFAULT):
        raise click.UsageError("--base-image conflicts with --toolchain-tag / --profile / -p")
    spec = select_full_image(options)
    if options["dry_run"]:
        plan = builds.plan_full_image(spec, Path("<packaged-context>"))
        show_full_image(spec, plan)
        print("Preview only; <packaged-context> is a placeholder. Source commits are unresolved;")
        print("base availability, source existence and GDB contents have not been verified.")
        if options["metadata_file"] is not None:
            print(f"Metadata destination: {options['metadata_file']} (not written in preview)")
        return
    with sources.ready_context() as build_context:
        plan = builds.plan_full_image(spec, build_context)
        show_full_image(spec, plan)
        click.echo("Checking KOS / kos-ports compatibility…")
        compatibility = builds.check_compatibility(spec)
        if compatibility.status != "ok":
            label = "Warning" if compatibility.status == "warning" else "Note"
            click.echo(f"{label}: {compatibility.message}", err=True)
        if (options["non_interactive"] or options["yes"]
                or prompt_choice("Do you want to continue ?", ["Yes", "No"]) == "Yes"):
            print("Running ...")
            builds.build_full_image(spec, plan, options["metadata_file"])
        else:
            print("Operation cancelled ... ")
            raise SystemExit(1)


def is_interactive():
    """Keep source/confirmation prompts out of non-terminal sessions."""
    return click.get_text_stream("stdin").isatty()


def select_full_image(options):
    """Validate explicit inputs and prompt only for unresolved source selections."""
    refs = {"kos_ref": options["kos_ref"], "kos_ports_ref": options["kos_ports_branch"],
            "gldc_ref": options["gldc_ref"]}
    missing = [name for name, value in refs.items() if value is None]
    spec = builds.FullImageBuild(
        namespace=options["username"], profile=options["profile"], gdb=options["gdb"],
        base_image=options["base_image"], image_tag=options["image_tag"],
        kos_origin=options["kos_origin"], kos_ports_origin=options["kos_ports_origin"],
        gldc_origin=options["gldc_origin"],
        **{name: "master" if value is None else value for name, value in refs.items()},
    )
    # Validate all explicit data before menus, HTTP, resource extraction or Docker.
    builds.plan_full_image(spec, Path("<packaged-context>"))
    if missing and (options["non_interactive"] or options["dry_run"] or not is_interactive()):
        flags = ", ".join("--" + name.replace("_", "-") for name in missing)
        raise click.UsageError(f"Explicit source refs required: {flags}")
    if (not options["dry_run"] and not options["non_interactive"] and not options["yes"]
            and not is_interactive()):
        raise click.UsageError("Use --non-interactive or --yes to build without confirmation")
    choosers = {"kos_ref": choose_snapshot_kos, "kos_ports_ref": choose_snapshot_kosports,
                "gldc_ref": choose_snapshot_gldc}
    spec = replace(spec, **{name: choosers[name]() for name in missing})
    builds.plan_full_image(spec, Path("<packaged-context>"))
    return spec


def show_full_image(spec, plan):
    """Report the authoritative base separately from the output namespace and tag."""
    print(f"Output image: {plan.image}")
    print(f"Base image: {builds.full_image_base(spec)}")
    repositories = spec.repositories()
    for name, label, ref in (("kos", "KOS", spec.kos_ref),
                             ("kos_ports", "kos-ports", spec.kos_ports_ref),
                             ("gldc", "GLdc", spec.gldc_ref)):
        print(f"{label}: {ref} from {repositories[name]}")
    print(f"GDB requested: {spec.gdb}")
    if spec.base_image is not None and spec.gdb:
        print("Custom base is used unchanged; its GDB contents have not been verified.")
    print(docker.display_command(plan.command))


@click.group()
def main():
    """Build images and list KOS development sources."""


def desktop_unavailable_reason(environ=None):
    """Return why the desktop app cannot start here, or None if it can.

    Checked before starting Qt, because Qt aborts the process when it finds no
    display, which would leave ``dcdocker gui`` without its browser fallback.
    """
    environ = os.environ if environ is None else environ
    if importlib.util.find_spec("PySide6") is None:
        return "The desktop app is not installed (desktop extra)"
    if not environ.get("DISPLAY") and not environ.get("WAYLAND_DISPLAY") \
            and environ.get("QT_QPA_PLATFORM") != "offscreen":
        return "No display is available for the desktop app"
    try:
        importlib.import_module("PySide6.QtWidgets")
    except ImportError as error:
        return f"The desktop app cannot load Qt ({error})"
    return None


@main.command()
@click.option("--host", default="127.0.0.1", show_default=True,
              help="Loopback host for the local browser GUI.")
@click.option("--port", default=0, type=click.IntRange(0, 65535), show_default=False,
              help="TCP port; 0 chooses an available local port.")
@click.option("--no-browser", is_flag=True, help="Print the URL without opening a browser.")
@click.option("--web", is_flag=True,
              help="Use the browser GUI even when the desktop app is installed.")
@click.pass_context
def gui(ctx, host, port, no_browser, web):
    """Open the dcdocker GUI: the desktop app if installed, else the browser GUI.

    The browser GUI is kept as a fallback (ADR-0003); --host, --port and
    --no-browser select it.
    """
    web_options = any(ctx.get_parameter_source(name) is not ParameterSource.DEFAULT
                      for name in ("host", "port", "no_browser"))
    if not web and not web_options:
        reason = desktop_unavailable_reason()
        if reason is None:
            # pylint: disable-next=import-outside-toplevel
            from dcdocker.desktop import app as desktop_app
            ctx.exit(desktop_app.main(["dcdocker-desktop"]))
        click.echo(f"{reason}; starting the browser GUI.", err=True)
    try:
        # Imported here so other commands do not load the HTTP server.
        from dcdocker.gui import server as gui_server  # pylint: disable=import-outside-toplevel
        gui_server.serve(host, port, open_browser=not no_browser)
    except ValueError as error:
        raise click.UsageError(str(error)) from error


@main.group()
def build():
    """Build the compiler toolchain or a complete KOS development image."""


build.add_command(toolchain_command, "dc-chain")
build.add_command(full_image_command, "kos-image")


@main.group(name="list")
def list_command():
    """List available KOS profiles and source snapshots."""


@list_command.command("profiles")
@click.option(
    "--kos-path",
    type=click.Path(exists=True, file_okay=False, resolve_path=True, path_type=Path),
    help="List profiles from this local KallistiOS checkout without fetching updates.",
)
@click.option("--kos-ref", help="Remote KOS branch, tag or full commit to inspect.")
@click.option("--refresh", is_flag=True, help="Ignore a fresh catalog cache and query upstream.")
@click.argument("prefix", required=False, default="", type=ProfilePrefixType())
def list_profiles(kos_path, kos_ref, refresh, prefix):
    """List Dreamcast toolchain profiles from KallistiOS sources."""
    if kos_path is not None:
        with sources.toolchain_checkout(kos_path, kos_ref) as source_path:
            click.echo(f"Source: {source_path}")
            for profile in sources.list_toolchain_profiles(source_path):
                if profile.startswith(prefix):
                    click.echo(profile)
        return
    source = defaults.KOS_PROFILES_URL
    if kos_ref is not None:
        source += f" (ref: {kos_ref})"
    else:
        source += " (default branch)"
    click.echo(f"Source: {source}")
    for profile in sources.fetch_toolchain_profiles(kos_ref, refresh):
        if profile.startswith(prefix):
            click.echo(profile)


# Keep the short spelling from the interactive workflow while retaining the
# grouped command documented for the rest of the listing commands.
main.add_command(list_profiles, "profiles")


@list_command.command("snapshots")
@click.argument(
    "source",
    type=click.Choice(("kos", "kos-ports", "gldc"), case_sensitive=False),
)
@click.option(
    "--year",
    type=click.IntRange(2000, 2099),
    help="Limit KOS or kos-ports snapshot tags to a 20YY year.",
)
@click.option("--refresh", is_flag=True, help="Ignore a fresh catalog cache and query upstream.")
@click.argument("prefix", required=False, default="", type=SnapshotPrefixType())
def list_snapshots(source, year, refresh, prefix):
    """List master, original releases and fork snapshots for SOURCE."""
    entries, errors = sources.discover_entries(source.lower(), year, use_cache=True,
                                               refresh=refresh)
    for group, message in errors.items():
        if message:
            click.echo(f"Warning: {group} unavailable. {message}", err=True)
    click.echo("TYPE\tORIGIN\tREF")
    for kind, ref in entries:
        if ref.startswith(prefix):
            click.echo(f"{kind}\t{sources.resolve_origin(ref)}\t{ref}")


def legacy_notice(command):
    """Emit one migration notice when a legacy script is executed."""
    click.echo(
        f"This script is a compatibility entry point; use `dcdocker build {command}`.", err=True
    )
