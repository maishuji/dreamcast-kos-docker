"""Git checkout and provenance helpers executed inside the ready-image build."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile


# Keep in step with dcdocker.defaults.REPOSITORIES and sources.resolve_origin (ADR-0006);
# a unit test compares them.
_GITHUB, _GITLAB = "https://github.com/", "https://gitlab.com/"
REPOSITORIES = {
    "kos": {"original": _GITHUB + "KallistiOS/KallistiOS.git",
            "fork": _GITHUB + "maishuji/KallistiOS.git"},
    "kos_ports": {"original": _GITHUB + "KallistiOS/kos-ports.git",
                  "fork": _GITHUB + "maishuji/kos-ports"},
    "gldc": {"original": _GITLAB + "simulant/GLdc.git",
             "fork": _GITLAB + "quentin.cartier.dev/GLdc.git"},
}
GLDC_REPOSITORY = REPOSITORIES["gldc"]["fork"]
RELEASE_TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")


def resolve_repository(source, ref, origin):
    """Map a source, ref and origin name to one of the fixed repositories."""
    if source not in REPOSITORIES or origin not in ("auto", "original", "fork"):
        raise ValueError(f"Unsupported source or origin: {source} {origin}")
    if origin == "auto":
        origin = "original" if ref == "master" or RELEASE_TAG.fullmatch(ref) else "fork"
    url = REPOSITORIES[source][origin]
    print(f"{source}: {ref} from the {origin} repository {url}", flush=True)
    return url
RECORD_DIRECTORY = Path("/usr/local/share/dcdocker")


def git(path, *arguments):
    """Return Git output and stop the recipe on any failure."""
    return subprocess.run(["git", "--no-optional-locks", "-C", str(path), *arguments],
                          check=True, text=True, stdout=subprocess.PIPE).stdout.strip()


def checkout(repository, ref, destination):
    """Fetch branch, tag, or full commit into a new directory with no fallback."""
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", ref) or ".." in ref:
        raise ValueError("Unsupported source ref")
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    git(destination, "init")
    git(destination, "remote", "add", "origin", repository)
    git(destination, "fetch", "--depth", "1", "origin", ref)
    git(destination, "checkout", "--detach", "FETCH_HEAD")
    commit = git(destination, "rev-parse", "--verify", "HEAD^{commit}")
    if re.fullmatch(r"[0-9a-fA-F]{40}", ref) and commit != ref.lower():
        raise ValueError("Fetched commit differs from requested commit")
    print(f"Resolved {repository} {ref} to {commit}", flush=True)
    return commit


def observe(path, requested):
    """Record an actual checkout, including modifications made by the recipe."""
    commit = git(path, "rev-parse", "--verify", "HEAD^{commit}")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Invalid source commit")
    dirty = bool(git(path, "status", "--porcelain=v1", "--untracked-files=all"))
    return {"repository": git(path, "remote", "get-url", "origin"),
            "requested_ref": requested, "commit": commit, "dirty": dirty,
            "state": "dirty" if dirty else "clean", "path": str(path),
            "evidence": "checkout inside Docker build"}


def save(path, data):
    """Write build-stage evidence into the image."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def ports_format(ports):
    """Tell the per-port Makefile tree (before Dec 2026) from the recipe.mk tree."""
    if (ports / "libGL/recipe.mk").is_file():
        return "recipe"
    if (ports / "libGL/Makefile").is_file():
        return "legacy"
    raise ValueError("kos-ports has neither libGL/Makefile nor libGL/recipe.mk; "
                     "unsupported kos-ports layout")


def prepare_gldc(ports, ref, selection_file, repository=GLDC_REPOSITORY):
    """Pin GLdc to the resolved commit of ``ref`` for either kos-ports layout."""
    if ports_format(ports) == "recipe":
        prepare_gldc_recipe(ports, ref, selection_file, repository)
    else:
        prepare_gldc_legacy(ports, ref, selection_file, repository)


def prepare_gldc_recipe(ports, ref, selection_file, repository=GLDC_REPOSITORY):
    """Point the libGL recipe at the archive of the resolved commit.

    The recipe downloads ``${libGL_GIT_REPO}/-/archive/${libGL_GIT_HASH}/...``.
    kos-ports includes ``version_override.mk`` after every recipe, so assignments
    there replace the recipe's repository and hash without editing it.
    """
    recipe = (ports / "libGL/recipe.mk").read_text(encoding="utf-8")
    if ("${libGL_GIT_REPO}/-/archive/${libGL_GIT_HASH}/" not in recipe
            or "version_override.mk" not in (ports / "Makefile").read_text(encoding="utf-8")):
        raise ValueError("Unsupported libGL recipe interface; cannot guarantee pinned GLdc")
    matches = re.findall(r"^libGL_PORTVERSION\s*:?=\s*([A-Za-z0-9_.-]+)\s*$", recipe,
                         re.MULTILINE)
    if len(matches) != 1:
        raise ValueError("Cannot determine libGL_PORTVERSION")
    with tempfile.TemporaryDirectory() as scratch:
        commit = checkout(repository, ref, Path(scratch) / "GLdc")
    web = repository.removesuffix(".git")
    with (ports / "version_override.mk").open("a", encoding="utf-8") as output:
        output.write(f"\n# Pinned GLdc prepared by dcdocker.\n"
                     f"libGL_GIT_REPO = {web}\n"
                     f"libGL_GIT_HASH = {commit}\n"
                     f"libGL_DOWNLOAD_SHA256 =\n")
    save(selection_file, {"layout": "recipe", "ports": str(ports), "version": matches[0],
                          "repository": repository, "requested_ref": ref, "commit": commit})


def prepare_gldc_legacy(ports, ref, selection_file, repository=GLDC_REPOSITORY):
    """Seed the port's dist checkout and disable its moving-ref update path."""
    makefile = ports / "libGL/Makefile"
    text = makefile.read_text(encoding="utf-8")
    download = (ports / "scripts/download.mk").read_text(encoding="utf-8")
    unpack = (ports / "scripts/unpack.mk").read_text(encoding="utf-8")
    if ('elif [ -z "${GIT_TAG}" ]' not in download
            or 'cp -r ../dist/${PORTNAME}-${PORTVERSION} .' not in unpack
            or "DOWNLOAD_FILES" in text or "GIT_REPOSITORY" not in text):
        raise ValueError("Unsupported libGL fetch/unpack interface; cannot guarantee pinned GLdc")
    values = {}
    for key in ("PORTNAME", "PORTVERSION"):
        matches = re.findall(rf"^{key}\s*:?=\s*([A-Za-z0-9_.-]+)\s*$", text, re.MULTILINE)
        if len(matches) != 1:
            raise ValueError(f"Cannot determine libGL {key}")
        values[key] = matches[0]
    name = values["PORTNAME"] + "-" + values["PORTVERSION"]
    commit = checkout(repository, ref, ports / "libGL/dist" / name)
    # A populated dist checkout plus GIT_TAG skips both clone and pull in download.mk.
    with makefile.open("a", encoding="utf-8") as output:
        output.write(f"\n# Pinned checkout prepared by dcdocker.\n"
                     f"override GIT_TAG := {commit}\n"
                     f"override GIT_REPOSITORY := {repository}\n")
    save(selection_file, {"path": str(ports / "libGL/build" / name), "repository": repository,
                          "requested_ref": ref, "commit": commit})


def record_gldc(selection_file, output, arch=None):
    """Observe the unpacked source used by make install before build-all can clean it."""
    selection = json.loads(selection_file.read_text(encoding="utf-8"))
    if selection.get("layout") == "recipe":
        save(output, observe_gldc_archive(selection, arch or os.environ["KOS_ARCH"]))
        return
    source = observe(Path(selection["path"]), selection["requested_ref"])
    if source["commit"] != selection["commit"]:
        raise ValueError("GLdc build used a different commit than the prepared checkout")
    if source["repository"] != selection.get("repository", source["repository"]):
        raise ValueError("GLdc build used a different repository than the prepared checkout")
    save(output, source)


def observe_gldc_archive(selection, arch):
    """Prove the installed libGL came from the archive of the selected commit."""
    ports, commit = Path(selection["ports"]), selection["commit"]
    build = ports / "libGL" / f"build-{arch}" / selection["version"]
    archive = build / f"GLdc-{commit}.tar.gz"
    if not (build / ".stamp_installed").is_file():
        raise ValueError(f"libGL is not installed: {build / '.stamp_installed'} is missing")
    if not archive.is_file():
        raise ValueError(f"GLdc build did not download the pinned archive {archive.name}")
    # GitLab serves `git archive` output, which stores the commit ID in the pax
    # global header: content evidence, not just the name we asked for.
    with tarfile.open(archive) as bundle:
        archived = bundle.pax_headers.get("comment")
    if archived != commit:
        raise ValueError(f"GLdc archive holds commit {archived or 'unknown'}, "
                         f"not the prepared {commit}")
    patched = (ports / "libGL/patches").is_dir() or (ports / "libGL/files").is_dir()
    return {"repository": selection["repository"], "requested_ref": selection["requested_ref"],
            "commit": commit, "dirty": patched, "state": "dirty" if patched else "clean",
            "path": str(build / f"libGL-{selection['version']}"),
            "evidence": "kos-ports recipe build of the archive of the resolved commit"}


def make(*arguments):
    """Run make with the KallistiOS environment the Dockerfile sourced."""
    subprocess.run([os.environ.get("KOS_MAKE", "make"), *arguments], check=True)


# Ports the old utils/build-all.sh could not build. kos-ports' recipe.mk rewrite
# (KallistiOS/kos-ports#165, Dec 2026) builds them all, so only old trees skip them.
LEGACY_BROKEN_PORTS = ("libjimtcl", "mruby", "libmp3", "liboggvorbisplay", "cglm")


def build_ports(ports, selection_file, record_file):
    """Build GLdc first (and record it), then every remaining port; any failure fails."""
    if ports_format(ports) == "recipe":
        if not os.environ.get("KOS_SYSROOT"):
            raise ValueError("This kos-ports snapshot uses recipe.mk ports, which need "
                             "KallistiOS v2.2.3 or newer (KOS_SYSROOT is not set). "
                             "Choose a newer KOS ref or an older kos-ports ref.")
        # Not `make` or `make stable`: `all` runs `update`, which moves git ports to
        # their latest commit, and `stable` ignores build failures.
        make("-C", str(ports), "libGL")
        record_gldc(selection_file, record_file)
        make("-C", str(ports), "-k", "all_nested")
        make("-C", str(ports), "clean")
        return
    for name in LEGACY_BROKEN_PORTS:
        if (ports / name).exists():
            print(f"Skipping {name}: it does not build in this older kos-ports layout.")
            shutil.rmtree(ports / name)
    make("-C", str(ports / "libGL"), "install")
    record_gldc(selection_file, record_file)
    subprocess.run([str(ports / "utils/build-all.sh")], check=True)


def main():
    """Use explicit subcommands so each Docker stage fails at the responsible operation."""
    action, *args = sys.argv[1:]
    if action == "checkout":
        checkout(*args)
    elif action == "checkout-source":
        source, origin, ref, destination = args
        checkout(resolve_repository(source, ref, origin), ref, destination)
    elif action == "prepare-gldc":
        ports, origin, ref = args
        prepare_gldc(Path(ports), ref, RECORD_DIRECTORY / "gldc-selection.json",
                     resolve_repository("gldc", ref, origin))
    elif action == "record-gldc":
        record_gldc(RECORD_DIRECTORY / "gldc-selection.json", RECORD_DIRECTORY / "gldc.json")
    elif action == "build-ports":
        build_ports(Path(args[0]), RECORD_DIRECTORY / "gldc-selection.json",
                    RECORD_DIRECTORY / "gldc.json")
    elif action == "record":
        sources = {"kos": observe(Path("/opt/toolchains/dc/kos"), os.environ["SNAPSHOT_KOS"]),
                   "kos_ports": observe(Path("/opt/toolchains/dc/kos-ports"),
                                        os.environ["SNAPSHOT_KOSPORTS"]),
                   "gldc": json.loads((RECORD_DIRECTORY / "gldc.json").read_text("utf-8"))}
        save(RECORD_DIRECTORY / "sources.json", {"schema_version": 1, "sources": sources})
        for name, source in sources.items():
            print(f"{name}: {source['commit']} ({source['state']})", flush=True)
    else:
        raise ValueError(f"Unknown source-build action: {action}")


if __name__ == "__main__":
    main()
