# Dreamcast KOS Docker Image

## Introduction

This repository provides tools for creating a ready-to-use Docker image for Dreamcast programming. The image can be used to set up a development container with VS Code ([Dev Containers](https://code.visualstudio.com/docs/devcontainers/containers)) and simplifies the configuration of the development environment.

## Components

The Docker image includes several key components:

- **dc-chain**: The toolchain. A Dockerfile exists in the KOS repository to build a Docker image.
  - [KallistiOS dc-chain Dockerfile](https://github.com/KallistiOS/KallistiOS/blob/master/utils/kos-chain/docker/Dockerfile)
- **KallistiOS (KOS)**: The Dreamcast SDK.
  - [KallistiOS GitHub](https://github.com/KallistiOS)
- **kos-ports**: Libraries ported for KOS on the Sega Dreamcast.
  - [kos-ports GitHub](https://github.com/KallistiOS/kos-ports)
- **mkdcdisc**: A tool to create a CDI image.
  - [mkdcdisc GitLab](https://gitlab.com/simulant/mkdcdisc)

*Note:* `master` and release tags such as `v2.2.2` are built from the original repositories listed above. Dated snapshots (`25DEC26`, GLdc `release/25DEC26`) and other branches or commits come from forks that publish those snapshots: `maishuji/KallistiOS`, `maishuji/kos-ports` and `quentin.cartier.dev/GLdc`. See [Source repositories](#source-repositories).

---

## Quick Start

Compile a Dreamcast program with the published image. You only need
[Docker](https://docs.docker.com/get-docker/); the image is built for amd64.

```sh
docker pull maishuji/dc-kos-image:16.2.0-06sep26
```

Create `hello.c`:

```c
#include <kos.h>

int main(void) {
    printf("Hello, Dreamcast!\n");
    return 0;
}
```

Build it from the same directory:

```sh
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD":/src -w /src \
  maishuji/dc-kos-image:16.2.0-06sep26 \
  bash -lc 'kos-cc -o hello.elf hello.c && mkdcdisc -N -e hello.elf -o hello.cdi'
```

This writes `hello.elf` and a disc image, `hello.cdi`. `--user` lets the
container write to your directory, and `bash -lc` loads the KOS environment.
The program prints to the debug console, not to the TV screen.

There is no `latest` tag. Other versions, including images with GDB, are listed
on [Docker Hub](https://hub.docker.com/r/maishuji/dc-kos-image/tags). For a
complete project, start from
[dreamcast-template](https://github.com/maishuji/dreamcast-template).

## Build Your Own Image

Follow these steps to choose the KOS, kos-ports and GLdc versions yourself.

### 1. Install prerequisites

Install [Docker](https://docs.docker.com/get-docker/) with a running daemon
and [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.14.0 or
newer. uv downloads Python 3.15 for development and for the system-wide
install, so no system Python is needed. Check Docker with:

```sh
docker info
```

Clone this repository and run the remaining commands from its root directory.
The build needs network access for Docker images, Alpine packages, and the KOS
source repositories. Git is not required on the host for the ready image;
source checkouts happen during the Docker build.

### 2. Install dcdocker

```sh
uv sync --locked --no-dev
```

This creates the project environment. Use `uv run --locked --no-dev dcdocker`
for commands from the checkout.

### 3. Build the image

```sh
uv run --locked --no-dev dcdocker build kos-image \
  --namespace yourname --image-tag latest
```

The command asks you to choose KOS, kos-ports, and GLdc source snapshots. For
each menu, choose the newest available snapshot or `master` when you want the
current development branch. `yourname` is the namespace for the local Docker
image; replace it with your Docker Hub username or another local name.

The build can take a while because Docker compiles KallistiOS and its ports.
When it finishes, the image is available locally as:

```text
yourname/dc-kos-image:latest
```

### 4. Start the development container

```sh
docker run --rm -it yourname/dc-kos-image:latest bash -l
```

The login shell loads the KOS development environment. The image includes the
compiler toolchain, KOS, kos-ports, GLdc, `mkdcdisc`, and common development
tools.

## User Guide

Building the toolchain separately is optional. The ready image normally uses
the published `maishuji/dc-chain:16.2.0` base, or its GDB variant with
`--gdb`. See the sections below when you need a different profile, source ref,
base image, or build mode.

For contributor setup, tests, linting, package checks, and CI, see the
[developer guide](docs/development.md).

### Install System-Wide (Linux)

Install the `dcdocker` command and the desktop app for all users:

```sh
make install-bundle
sudo make install
```

`make install-bundle` runs as your user and uses uv to build a self-contained
environment in `build/install/` from the locked dependencies, so root does not
need uv. It also checks that Qt loads without a display and warns about
missing system libraries. `sudo make install` copies the environment to `/usr/local/lib/dcdocker` and adds:

- `/usr/local/bin/dcdocker`: the CLI.
- `/usr/local/bin/dcdocker-desktop`: the desktop app.
- `/usr/local/share/applications/dcdocker.desktop`: a menu entry that starts
  the desktop app without a terminal.
- `/usr/local/share/icons/hicolor/scalable/apps/dcdocker.svg`: the app icon.

The desktop app adds about 250 MB (Qt 6). For the CLI and the browser GUI only
(about 90 MB with its Python, no menu entry), build the bundle with
`make install-bundle INSTALL_EXTRAS=`. Switching between the two rebuilds the
bundle.

The environment runs on its own copy of CPython 3.15, installed with it under
`/usr/local/lib/dcdocker/python`, so it does not depend on the system's Python
or on anything in your home directory. That copy adds about 90 MB, and **Help ▸
About** shows its version. It is updated by rebuilding the bundle after the
pinned version (`BUNDLED_PYTHON` in the Makefile) is raised. To use an existing
interpreter instead, give its path, for example
`make install-bundle INSTALL_PYTHON=/usr/bin/python3`; it must be Python 3.11 or
newer and readable by every user (avoid uv-managed, pyenv or conda interpreters
under a home directory).
`sudo make install` never rebuilds; it stops with an error if the bundle is
missing or older than the sources. Set
`PREFIX=$HOME/.local` to install for your user only, without `sudo`. For
packaging, use `DESTDIR` to stage the files.

If Qt cannot load (for example, a missing system library), run
`dcdocker-desktop --check` to see which library is missing.

After you pull changes, run both commands again. Remove the installation with
`sudo make uninstall`, using the same `PREFIX`.

### Use the Desktop App

Start the desktop app from the repository environment:

```sh
make desktop
```

After a [system-wide installation](#install-system-wide-linux), choose
**dcdocker** in the application menu, or run `dcdocker-desktop` or
`dcdocker gui`. Starting it again raises the open window instead of opening a
second one.

![Desktop app showing a build plan](docs/images/desktop-plan.png)

The app uses the same Docker daemon and build configuration as the CLI. It
supports toolchain and full-image builds, source discovery, plan previews, live
build logs, and cancellation. Discovery and preview do not start Docker; Build
starts one local job at a time. Closing the window during a build asks whether
to cancel it, and quitting waits for Docker to stop.

**Discover** always fetches the current list, so a tag you pushed a minute ago
appears right away. If the network is down, it shows the list cached within the
last hour and says so in the status bar. After Discover, the list of choices
opens. It shows `master` (the original repository's moving branch) first, then
two groups under grey headings, each newest first:

- **Original releases:** release tags such as `v2.2.2` from the original
  KallistiOS and kos-ports repositories. They are long-lived and coarse.
- **Fork snapshots:** dated snapshots such as `25DEC26` (GLdc
  `release/25DEC26`) from the forks. They are tested combinations of the three
  sources, published more often.

GLdc has no release group: its only release tags date from 2019. If one group
cannot be fetched, the other is still shown, and the status bar names the
group that failed. The browser GUI shows the same refs as suggestions, each
labelled with its group.

The status bar at the bottom shows progress, the elapsed time of a running
build, and errors; hover over a long message to read all of it. The
**Build log** tab title shows whether the last build is running (`•`),
succeeded (`✓`) or failed (`✕`).

| Shortcut | Action |
| --- | --- |
| F5 | Preview the build plan |
| Ctrl+B | Start the build |
| Ctrl+R | Reload the Sources tab, bypassing its cache |
| Ctrl+Q | Quit (asks first if a build is running) |

**Build ▸ Open build logs folder** opens the logs in the file manager, and
**Help ▸ About dcdocker** shows the version and file locations.

When a build finishes, fails, or is cancelled, the app shows a desktop
notification. A failed build opens a failure panel with the first error, the
failing build step, the exit code, and buttons to open the full log, copy the
error, or show the log folder.

![Desktop app showing a failed toolchain build](docs/images/desktop-build-failure.png)

Every build writes a full log, and the **History** tab lists past builds.
Select a build (or double-click it, or press Enter) to see its details below
the list: when it ran, its result, the settings it used and, for a failure,
the error. **Use these settings** puts that build's settings back into the
form, for example to retry a failed build with one ref changed. **Show log**
shows the end of the log in the app. The details also offer *Copy image tag*,
*Copy error* (failed builds only), *Open log in editor* and *Show in folder*;
right-click a build for the same actions. Ctrl+C copies the selected image
tag, and Tab moves from the list to the buttons.

Files live under `$XDG_STATE_HOME/dcdocker/` (default
`~/.local/state/dcdocker/`):

- `builds/*.log`: one full log per build. The 50 most recent logs are kept, up
  to 200 MB in total.
- `builds/history.jsonl`: one record per finished build.
- `desktop.log`: app diagnostics, useful when reporting a bug.

#### Sources tab

The **Sources** tab, next to History, lists the newest commits inside the
selected KOS, kos-ports and GLdc refs, one panel each. Use it to check what a
snapshot, release or `master` contains before you build.

![Sources tab listing the commits of three refs](docs/images/desktop-sources.png)

- Each panel header shows the ref, whether it comes from the `original`
  repository or the `fork`, a link to the repository, and the **newest commit
  date** in bold. The newest commit is bold in the list; merges are grey.
- Choosing a ref loads its panel at once; typing loads it after a short pause.
  Nothing is fetched while another tab is shown.
- **Show** selects 25, 50 or 100 commits. **Filter** matches subject, author or
  SHA in all three panels.
- Double-click a commit or press Enter to open it in the browser. Ctrl+C copies
  its full SHA; right-click for more copy actions.
- ⟳ reloads one panel and **View ▸ Refresh sources** (Ctrl+R) reloads all
  three, bypassing the cache.

The lists come from a shallow `git fetch` of the repository the build would
use, so they need `git` but no GitHub or GitLab API quota or account.
Results are cached under `$XDG_CACHE_HOME/dcdocker/`:

| Ref | Cached for |
| --- | --- |
| Full commit ID | Always |
| Release (`v2.2.2`) or dated snapshot (`25DEC26`, `release/25DEC26`) | 24 hours |
| `master` and other branches | 5 minutes |

A misspelled ref says so in its panel, and the tab title shows `⚠`. Short
commit IDs cannot be fetched by Git; type the full 40-character ID. The tab
only applies to *Complete KOS image* builds.

#### Themes

Choose **View ▸ Theme**: *System* (the desktop's colours, the default),
*Light*, *Dark* or *Cherry*. The change applies at once and is remembered.

| Dark | Cherry |
| --- | --- |
| ![Desktop app in the Dark theme](docs/images/desktop-theme-dark.png) | ![Desktop app in the Cherry theme](docs/images/desktop-theme-cherry.png) |

Form values, the theme, the Sources commit count, and the window size and
layout are saved in
`$XDG_CONFIG_HOME/dcdocker/desktop.json` (default
`~/.config/dcdocker/desktop.json`). Keep the CLI for scripts and other
unattended automation.

### Use the Browser GUI

The browser GUI is a fallback for systems without the desktop app. Start it
with:

```sh
make gui            # from the repository
dcdocker gui --web  # after installation
```

`dcdocker gui` starts the browser GUI automatically when the desktop app is
not installed, Qt cannot load, or no display is available (for example over
SSH). The browser GUI binds to loopback and opens a browser window.
Use `--no-browser` to print the local URL instead, or
`--host 127.0.0.1 --port 8080` to choose the listening address and port; any
of these options also selects the browser GUI.

It offers the same builds, discovery, previews, logs, and cancellation as the
desktop app, and writes the same build logs and history. Closing the browser
does not cancel a running job, but stopping the server (Ctrl+C) cancels it and
waits for Docker to stop. It shows the 20 most recent finished jobs.

### List Profiles and Snapshots

List available Dreamcast toolchain profiles:

```sh
dcdocker list profiles
dcdocker list profiles --kos-path /path/to/KallistiOS
dcdocker list profiles 16
dcdocker profiles 16
```

The remote form queries only the KallistiOS profile-directory metadata; it does
not clone the repository or download profile contents. `--kos-ref` can select a
branch, tag, or full commit. The local form reads the checkout as-is and does
not fetch updates. Both forms are read-only and do not invoke Docker.

Remote profile and snapshot catalogs are cached for one hour under
`$XDG_CACHE_HOME/dcdocker` (or `~/.cache/dcdocker`). Use `--refresh` to bypass a
fresh cache entry:

```sh
dcdocker list profiles --refresh
dcdocker list snapshots kos --refresh
```

The cache is keyed by the API endpoint and requested ref. Expired or corrupt
entries are refreshed; failed requests are never cached, and stale results are
not silently used after a failed refresh. The **Discover** buttons of the
desktop app and the browser GUI always refresh. If that fetch fails, the
desktop app shows a cache entry under an hour old, labeled *Offline*; the
browser GUI shows the error.

The optional final argument is a prefix filter and supports shell completion.
After the catalog has been populated once, type a prefix and press Tab to see
matching profiles or snapshot refs. Completion reads only the fresh local
cache, so it never starts a network request during Tab completion:

```sh
dcdocker profiles 16<TAB>
dcdocker list snapshots kos 01<TAB>
```

The full-image source-ref options use the same source-aware suggestions:

```sh
dcdocker build kos-image --kos-ref 01<TAB>
dcdocker build kos-image --kos-ports-ref 01<TAB>
dcdocker build kos-image --gldc-ref release/<TAB>
```

`--kos-ref` on `build dc-chain` is intentionally not completed from this
catalog yet: that command checks out the official KallistiOS repository,
whereas the snapshot catalog is for the fork used by the full-image workflow.

Enable Click completion once for the shell you use:

```sh
# Bash
eval "$(_DCDOCKER_COMPLETE=bash_source dcdocker)"

# Zsh
eval "$(_DCDOCKER_COMPLETE=zsh_source dcdocker)"

# Fish
_DCDOCKER_COMPLETE=fish_source dcdocker | source
```

If the cache is empty or expired, completion returns no dynamic suggestions;
run the corresponding listing command or add `--refresh` first. The numbered
menus used by `build kos-image` remain separate and do not provide inline Tab
completion.

List source snapshot choices without starting a build:

```sh
dcdocker list snapshots kos
dcdocker list snapshots kos-ports --year 2025
dcdocker list snapshots gldc
```

The output has three columns: `TYPE` (`branch`, `release` or `tag`), `ORIGIN`
(`original` or `fork`, the repository the ref is built from) and `REF`. It lists
`master` first, then the original repository's release tags (KOS and
kos-ports, newest version first), then the fork's dated snapshots (`DDMONYY`
tags, or GLdc `release/*` branches, newest first). `--year` limits the
snapshots and leaves out releases. If one group cannot be fetched, a warning
names it and the other group is still listed. Snapshot listing
uses the same bounded pagination and provider-error handling as interactive
build selection. These commands require network access unless profiles are
listed with `--kos-path`.

### Build a Ready-to-Use Image

The command uses its packaged Docker context from any working directory. A local KallistiOS checkout is not required; the Dockerfile clones the sources inside the image.

```sh
# Interactive source selection in a terminal; default toolchain tag 16.2.0.
uv run --locked --no-dev dcdocker build kos-image --namespace yourname

# Or select a toolchain image tag explicitly.
uv run --locked --no-dev dcdocker build kos-image -u yourname --toolchain-tag 16.2.0

# Optionally select a kos-ports branch and skip its snapshot menu.
uv run --locked --no-dev dcdocker build kos-image -u yourname --kos-ports-ref feature/my-branch
```

| Option | Required | Meaning |
| --- | --- | --- |
| `-u`, `--namespace`, `--username` | Yes | Namespace for the resulting `dc-kos-image` image. |
| `--toolchain-tag`, `-p`, `--profile` | No | Base toolchain image tag; defaults to `16.2.0`. |
| `-g`, `--gdb` | No | Use the `dc-chain-gdb` base image and add `gdb-` after the profile in the output tag. |
| `--kos-ref` | For automation | KOS branch, tag or full 40-character commit ID; skips its source menu and discovery request. |
| `--kos-ports-ref`, `--kos-ports-branch` | For automation | kos-ports branch, tag or full 40-character commit ID; skips its source menu and discovery request. |
| `--gldc-ref` | For automation | GLdc branch, tag or full 40-character commit ID; skips its source menu and discovery request. |
| `--kos-origin`, `--kos-ports-origin`, `--gldc-origin` | No | Repository of that source: `original`, `fork` or `auto` (default). See [Source repositories](#source-repositories). |
| `--base-image` | No | Complete base reference, including registry/port, tag or digest. Conflicts with an explicitly supplied `--toolchain-tag`, `--profile`, or `-p`. |
| `--image-tag` | For untagged/digest-only custom bases | Output tag override; independent of the base tag. |
| `--non-interactive` | No | Require all three refs and execute without reading stdin or confirming. |
| `--yes` | No | Skip final confirmation only; missing refs still require terminal menus. |
| `--dry-run` | No | Offline preview requiring all three refs; no prompts, HTTP, Git, Docker, or temporary context. |
| `--metadata-file` | No | Write version 1 build metadata to a new JSON file; never written by dry-run. |
| `--help` | No | Display command-line help and exit. |

For a fully specified build from a terminal or CI:

```sh
uv run --locked --no-dev dcdocker build kos-image --namespace yourname \
  --kos-ref master --kos-ports-ref master --gldc-ref master --non-interactive

# Preview the same build without contacting GitHub, GitLab or Docker.
uv run --locked --no-dev dcdocker build kos-image --namespace yourname \
  --kos-ref master --kos-ports-ref master --gldc-ref master --dry-run
```

Explicit refs bypass their discovery requests. Execution may still need network access for Git clones inside Docker, packages, and base images. Refs support branches/tags containing ASCII letters, digits, dots, underscores, slashes and hyphens. They must start with a letter, digit or underscore and cannot contain empty/dot-prefixed components, `..`, a trailing dot, or `.lock` component suffixes. All three sources also accept full 40-character Git commit IDs. Each requested ref is fetched once and checked out detached; a missing or inaccessible ref fails without falling back to the default branch. Use `refs/heads/<name>` or `refs/tags/<name>` to distinguish an ambiguous branch/tag name. Abbreviated hashes are not supported as commit pins.

Enter the **number** beside each choice when prompted:

1. **KOS:** the command fetches the original releases and the fork's snapshots, then offers `master` (the original repository's moving branch), `original releases`, and one `YYYY fork snapshots` entry per year (newest first). Choose `master`, or a group and then a ref; refs are listed newest first.
2. **kos-ports:** the same menus for kos-ports. This step is skipped when `--kos-ports-branch` is supplied.
3. **GLdc:** choose `master` (original repository) or one of the fork's `release/` branches.
4. **Confirmation:** review the selected versions and the printed Docker command. Enter `1` for **Yes** to build or `2` for **No** to cancel. Cancellation exits with status 1.

#### Source repositories

Each source is fetched from its original repository or from a fork, both configured in [`src/dcdocker/defaults.py`](src/dcdocker/defaults.py):

| Source | Original | Fork |
| --- | --- | --- |
| KOS | `KallistiOS/KallistiOS` | `maishuji/KallistiOS` |
| kos-ports | `KallistiOS/kos-ports` | `maishuji/kos-ports` |
| GLdc | `simulant/GLdc` (GitLab) | `quentin.cartier.dev/GLdc` (GitLab) |

With the default origin `auto`, `master` and release tags (`vX.Y.Z`) come from the original, and every other ref (dated snapshots, branches, commit IDs) from the fork. `--kos-origin`, `--kos-ports-origin` and `--gldc-origin` choose `original` or `fork` explicitly, for example `--kos-origin original` to rebuild a commit recorded from an original `master` build. The build summary, the desktop preview and the build log show each source's repository. With `--metadata-file`, the build also fails if the image records another repository, as it does for a pinned commit that differs.

**Compatibility check:** kos-ports switched to `recipe.mk` ports in December 2026, and those need KallistiOS v2.2.3 or newer (`KOS_SYSROOT`). Before a build starts, `dcdocker build kos-image` reads `libGL/recipe.mk` from the chosen kos-ports ref and `environ_base.sh` from the chosen KOS ref, each in its resolved repository, and prints a warning for a combination such as KOS `v2.2.2` with kos-ports `25DEC26`. `v2.2.2` with kos-ports `v2.2.2`, or `master` with `master`, is fine. The desktop app runs the same check in the background after *Preview plan* and adds it to the plan. *Build* runs it before starting Docker: when it warns, the app asks whether to build anyway (the default is Cancel). The check uses `raw.githubusercontent.com`, not the rate-limited API. It only warns and never blocks a build; when it cannot run, it says so. `--dry-run` stays offline and skips it.

The snapshot menus list the forks' dated snapshots. Years come from uppercase `DDMONYY` tags, interpreting `YY` as 2000–2099; unrelated tag names do not create year choices. Releases are the original repositories' `vX.Y.Z` tags, sorted by version (`v2.10.0` before `v2.2.2`); `original releases` appears only when there are some. With empty catalogs, only `master` is offered. GLdc's `master` is always listed and builds the original repository's branch. The GUIs and `dcdocker list snapshots` use the same order. `master` selects the repository's moving branch, so later builds can use different source revisions.

On a terminal, only omitted refs are prompted for. Without a terminal, all three refs are required, plus `--non-interactive` or `--yes` to execute. `--yes` skips confirmation but does not choose missing refs. Dry-run always requires explicit refs and performs no source discovery or external execution, even on a terminal.

The printed Docker command uses an owned context that is removed after execution. Dry-run displays `<packaged-context>` or `<fresh-kos>` placeholders instead of creating directories. It reports unresolved commits and unverified base/source availability; it cannot prove that a build will succeed. Repeat builds through the CLI or use the direct-Docker recipe path below.

If discovery fails, the script reports the affected source and the connection, timeout, HTTP, or response-format problem and exits with status 1. When only one of a source's two catalogs (original releases, fork snapshots) fails, it prints a warning and offers the other. Discovery never silently selects `master` after a failure. Each catalog is fetched once per selection, with pages of up to 100 refs and a limit of 20 pages. GitHub Link and GitLab pagination headers are supported; full pages without headers trigger another page request. Duplicate refs are deduplicated, while repeated pages, invalid pagination and exhausted limits fail instead of offering incomplete results. Requests use a 30-second timeout; rate-limit responses (403/429) fail immediately without automatic retries or sleeps. Supply explicit refs to bypass discovery. EOF or Ctrl-C aborts without starting a build when entered at a prompt. Missing build-context files or Docker produce an actionable error instead of a traceback.

`--kos-ports-branch` is passed unchanged to the existing Docker build argument `snapshot_kosports`. For a direct build, use `docker build --build-arg snapshot_kosports=feature/my-branch -t yourname/dc-kos-image:custom ./src/dcdocker/assets/kos-ready/`. Direct builds default every ref to `master`. The `kos_origin`, `kosports_origin` and `gldc_origin` build arguments accept `original`, `fork` or `auto` (default), with the same rule as the CLI; the recipe only builds the six repositories in the table above.

**Selecting the base image:** the CLI resolves the default to `maishuji/dc-chain:<toolchain-tag>` or `maishuji/dc-chain-gdb:<toolchain-tag>` and passes that complete reference as Docker's `base_image` argument. The [Dockerfile](src/dcdocker/assets/kos-ready/Dockerfile) now uses `ARG base_image=maishuji/dc-chain:16.2.0` and `FROM ${base_image}`. Its old `dc_chain_version` argument has been removed. `--namespace` names only the output image.

For direct Docker builds, use a complete base reference:

```sh
docker build --build-arg base_image=yourname/dc-chain:16.2.0 \
  --build-arg snapshot_kos=master --build-arg snapshot_kosports=master \
  --build-arg snapshot_gldc=master -t yourname/dc-kos-image:custom \
  ./src/dcdocker/assets/kos-ready/
```

### Build the Toolchain (Optional)

By default, the toolchain command makes a fresh shallow clone of `https://github.com/KallistiOS/KallistiOS.git` in a temporary directory. It uses the remote's default branch and builds with that checkout's `utils/kos-chain/docker/Dockerfile`, using the same checkout as the Docker build context. The temporary checkout is removed after the build, including on failure. Each invocation needs Git and network access; later invocations can use newer upstream sources.

To select an upstream branch, tag or full commit, use `--kos-ref REF`. This fetches the requested ref into a fresh detached checkout and conflicts with `--kos-path`. To use a fork or local changes, pass `--kos-path /path/to/KallistiOS`. The command uses that directory as-is: it does not fetch updates or modify the checkout. It reports the source path, origin repository when available, actual HEAD commit, and clean/dirty state before building. Git inspection disables optional index writes. Valid source directories without `.git` remain usable and report an unknown commit and dirty state; missing or failed Git inspection is also explicit. HTTP origin credentials and query parameters are omitted from reports. Docker may still need network access to download images, packages, and compiler sources in either mode.

The selected sources must contain `utils/kos-chain/docker/Dockerfile` and the chosen profile under `utils/kos-chain/profiles/dreamcast`. See the upstream [KOS Toolchain Profiles](https://github.com/KallistiOS/KallistiOS/tree/master/utils/kos-chain/profiles/dreamcast), or the profiles in your local checkout when using `--kos-path`.

`--profile` has two related roles: the toolchain command selects a source profile (the `.mk` filename without its extension) and uses that name as the output tag; the full-image command selects an already-built Docker image tag. A profile existing upstream does not guarantee that a matching image is published. The default `16.2.0` is available as an upstream profile and as the published `maishuji/dc-chain:16.2.0` image.

The upstream `stable` profile is also valid, but its compiler selection can change over time; build and provide an image tagged `stable` before using it in the full-image command. For GDB builds, provide the matching `dc-chain-gdb:<profile>` image locally or in the registry. If it is unavailable, build it with `--use-gdb` and follow **Use Your Own Toolchain in the Full Image** below.

From this repository, run:

```sh
# Use the default profile: creates yourname/dc-chain:16.2.0.
uv run --locked --no-dev dcdocker build dc-chain --namespace yourname

# Choose a profile supported by upstream KallistiOS.
uv run --locked --no-dev dcdocker build dc-chain -u yourname -p 16.2.0

# Or build from an existing checkout, including any local changes.
uv run --locked --no-dev dcdocker build dc-chain -u yourname -p 16.2.0 --kos-path /opt/toolchains/dc/kos
```

| Option | Required | Meaning |
| --- | --- | --- |
| `-u`, `--namespace`, `--username` | Yes | Namespace for the resulting `dc-chain` image. |
| `-p`, `--profile` | No | Toolchain build profile and output image tag; defaults to `16.2.0`. |
| `-g`, `--gdb`, `--use-gdb` | No | Include GDB using the upstream `include_gdb=1` build argument; output `<username>/dc-chain-gdb:<profile>`. |
| `--kos-path` | No | Use an existing local KallistiOS source directory instead of a fresh upstream checkout. No updates are fetched. |
| `--kos-ref` | No | Fetch an upstream branch, tag or full commit into a detached checkout; conflicts with `--kos-path`. |
| `--image-tag` | No | Override the output tag while keeping the selected source profile. |
| `--non-interactive` | No | Explicitly request execution without stdin (toolchain builds already have no menus). |
| `--dry-run` | No | Print inputs and planned clone/build commands without executing them. |
| `--metadata-file` | No | Write version 1 build metadata to a new JSON file; never written by dry-run. |
| `--help` | No | Display command-line help and exit. |

Unless `--dry-run` is supplied, this command starts the Docker build immediately, without a confirmation prompt. Before Docker runs, it checks that the selected `profiles/dreamcast/<profile>.mk` is readable and the Dockerfile declares `ARG profile`. Custom local profiles are supported. It passes `makejobs=4` only when the Dockerfile declares that argument; otherwise it reports that upstream concurrency defaults apply. Without `--use-gdb`, it passes `include_gdb=0` only when declared and produces `<username>/dc-chain:<profile>`.

With `--use-gdb`, it passes `include_gdb=1` and builds the toolchain and GDB together in a single image, `<username>/dc-chain-gdb:<profile>`. To also create an image without GDB, run the command separately without the flag. GDB builds require a KallistiOS Dockerfile that declares `ARG include_gdb`; update your checkout if the command reports that this argument is unsupported. Declaration checks support instruction case, whitespace, quoted defaults and line continuations, and ignore comments and shell heredoc contents. These checks establish the declared interface, not whether the recipe correctly uses each argument. Dry-run does not read the checkout and shows optional arguments as conditional on these checks.

```sh
uv run --locked --no-dev dcdocker build dc-chain -u yourname -p 16.2.0 --gdb

# Offline preview; output tag differs from the selected profile.
uv run --locked --no-dev dcdocker build dc-chain -u yourname -p 16.2.0 \
  --image-tag my-toolchain --dry-run
```

### Source Pins and Build Metadata

Use a full commit ID for each source you want to pin. Branches and tags can move, and Docker may reuse a cached source-fetch layer. The recorded commits identify the checkouts used by that build, including cached layers. Pinning sources does not make the entire image reproducible: base tags, package repositories, compiler downloads and other tools can still change.

```sh
# Replace the placeholder with a full upstream commit ID.
dcdocker build dc-chain --namespace yourname --kos-ref FULL_KOS_COMMIT \
  --metadata-file toolchain-build.json

dcdocker build kos-image --namespace yourname \
  --kos-ref FULL_KOS_COMMIT --kos-ports-ref FULL_PORTS_COMMIT \
  --gldc-ref FULL_GLDC_COMMIT --non-interactive --metadata-file kos-build.json
```

The ready-image recipe supports both kos-ports layouts and pins GLdc to the commit your GLdc ref resolves to:

- **Per-port Makefiles** (kos-ports before December 2026): it seeds GLdc's `libGL/dist` checkout, fixes its `GIT_TAG` to the resolved commit to prevent a pull, verifies the unpacked source used by `make install`, and builds the other ports with `utils/build-all.sh`, skipping `libjimtcl`, `mruby`, `libmp3`, `liboggvorbisplay` and `cglm`, which that script cannot build.
- **`recipe.mk` ports** (from December 2026, needs KallistiOS v2.2.3 or newer): it sets `libGL_GIT_REPO` and `libGL_GIT_HASH` in `version_override.mk`, so kos-ports downloads the archive of that commit, and verifies the archive. It then runs `make -k all_nested`, not `make`: the default target also updates git-based ports to their latest commit. Every port is built.

In both layouts a port that fails to build fails the image, as far as kos-ports reports the failure: the recipe Makefile only checks the last of several patches or installed files. Some recipe ports require a floating-point ABI; `miniaudio` (used by `raylib4dc`) needs `KOS_SH4_PRECISION=-m4-single`, the default in `environ.sh`. With another precision, the image build fails instead of skipping those ports. Unsupported layouts fail clearly. Source observations are embedded at `/usr/local/share/dcdocker/sources.json`; build logs show commits when those stages execute.

`--metadata-file` requires a new file in an existing writable directory, outside any selected local KOS source directory. Existing files are never overwritten. A report starts as `running`, then records `success`, `failed` or `cancelled`. A killed process or failed final write can leave `running`; that is not success. Metadata errors cause a nonzero exit even when Docker has already built the image. Reports include requested/resolved refs, local source state, the Dockerfile SHA-256, profile/GDB request, output image ID and base reference. A base digest is recorded only for a digest-qualified input; moving base tags remain unresolved.

Full-image reports read embedded source evidence from the exact output ID written by Docker's `--iidfile`. Collection creates a stopped container, copies the manifest, and removes that container and its anonymous volumes; it never starts the image or pulls for inspection. See [build metadata version 1](docs/build-metadata.md) for fields and evidence limits.

### Use Your Own Toolchain in the Full Image

Use `--base-image` with the complete reference; no Dockerfile edit is needed:

```sh
uv run --locked --no-dev dcdocker build kos-image --namespace yourname \
  --base-image yourname/dc-chain:16.2.0 \
  --kos-ref master --kos-ports-ref master --gldc-ref master --non-interactive

uv run --locked --no-dev dcdocker build kos-image --namespace yourname \
  --base-image registry.example:5000/team/dc-chain-gdb:16.2.0 --gdb \
  --image-tag my-development-image \
  --kos-ref master --kos-ports-ref master --gldc-ref master --non-interactive
```

Custom bases may use a registry port, tag, or complete SHA-256/SHA-384/SHA-512 digest. An untagged or digest-only reference requires `--image-tag`. A custom reference containing a tag can supply the generated output tag prefix. Do not combine `--base-image` with an explicit `--toolchain-tag` or its legacy aliases; the implicit default is not a conflict.

`--base-image` is authoritative. Adding `--gdb` affects generated output naming but does not rewrite the custom base or verify its contents. The full-image recipe still requires an Alpine-compatible base and the KOS toolchain layout.

The alternative [`kos-alpine/Dockerfile`](kos-alpine/Dockerfile) is retained as a legacy direct-Docker recipe, not as a second `dcdocker build kos-image` variant. It has different fixed snapshots, ports, and tools and does not embed source provenance. See the [image variant decision](docs/image-variants.md). It defaults to `dc_chain_version=16.2.0`; override it with `--build-arg dc_chain_version=<tag>` when building that Dockerfile directly.

### Generated Image Tags

The full-image command keeps readable names for `master`, uppercase `DDMONYY` snapshots, GLdc `release/DDMONYY` branches, and KOS and kos-ports release tags (`vX.Y.Z`). It starts with the selected base tag, adds `gdb-` when requested, and uses `latest` for KOS `master`. Non-master ports and GLdc refs add `-kp` and `-gl` components.

For other branch/tag combinations, refs are lowercased and unsupported tag characters such as `/` become `-`. A final `-r<12-hex>` SHA-256 discriminator derived from the three original refs distinguishes case changes and normalization collisions. This deliberately changes generated names for arbitrary branches; date snapshots and all-master names stay unchanged. The discriminator identifies requested names, not resolved commits. When an explicit origin differs from the `auto` result, for example `--kos-origin fork` with `master`, the discriminator also covers the three resolved origins, so such a build never reuses the tag of the default one.

| Base tag | KOS | kos-ports | GLdc | Generated output tag |
| --- | --- | --- | --- | --- |
| `16.2.0` | `master` | `master` | `master` | `16.2.0-latest` |
| `16.2.0` | `01MAR25` | `01MAR25` | `release/01MAR25` | `16.2.0-01mar25-kp01mar25-gl01mar25` |
| `16.2.0` | `v2.2.2` | `v2.2.2` | `master` | `16.2.0-v2.2.2-kpv2.2.2` |
| `16.2.0` | `master` | `feature/my-branch` | `master` | `16.2.0-latest-kpfeature-my-branch-rc8a522861d62` |

`--image-tag` replaces the entire generated tag. Tags use 1–128 ASCII letters, digits, underscores, dots or hyphens and must begin with a letter, digit or underscore. Oversized generated tags fail with guidance to set `--image-tag`; refs are never truncated for checkout. See [Docker image reference documentation](https://docs.docker.com/reference/cli/docker/image/tag/) for registry and repository naming.

### Run the Container

Find the image name and tag after the build:

```sh
docker image ls yourname/dc-kos-image
```

For example, after using profile `16.2.0` and selecting `master` for all three components:

```sh
docker run --rm -it yourname/dc-kos-image:16.2.0-latest bash -l
```

Use the tag from your own build. The login shell (`bash -l`) loads `/etc/profile`, where the Dockerfile sources `/opt/toolchains/dc/kos/environ.sh` to configure the development environment.

Both Dockerfiles include `uv` and `uvx`. The ready-to-use image installs `cpplint` with `uv tool install` for the default non-root user, using Alpine's Python. Run `cpplint --version` to check it.

### Troubleshooting

| Symptom | What to check |
| --- | --- |
| `ModuleNotFoundError` for `dcdocker`, `click`, or `requests` | Run `make create-env` and use `uv run --locked --no-dev dcdocker`, or reinstall the local tool. |
| `dcdocker: command not found` | Run `uv sync --locked` in the checkout or `uv tool install .`; ensure the chosen installation’s binary directory is on `PATH`. |
| `uv: command not found` | Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and ensure its installation directory is on `PATH`. |
| Docker is missing or cannot connect to its daemon | Check that Docker is installed, running, and accessible with `docker info`. |
| KallistiOS cloning fails | Check that Git is installed and GitHub is reachable, or supply an existing checkout with `--kos-path`. |
| The local KallistiOS path is invalid or its Dockerfile cannot be read | Check the directory passed to `--kos-path` and ensure it contains `utils/kos-chain/docker/Dockerfile`. Omit the option to clone fresh sources. |
| The selected profile is missing or `ARG profile` is unsupported | Check `utils/kos-chain/profiles/dreamcast/<profile>.mk` and the Dockerfile in the selected checkout. Use a compatible checkout or choose one of its profiles. |
| Packaged build assets cannot be prepared | Reinstall the package and check temporary-directory access. For direct Docker builds, use `src/dcdocker/assets/kos-ready/` from the checkout root. |
| The base image cannot be found or pulled | Check `--toolchain-tag` or the complete `--base-image` reference and registry access. |
| `Explicit source refs required` | Supply all three refs for non-terminal builds and dry-run. Use `--non-interactive` or `--yes` to authorize execution without confirmation. |
| `apk` reports `DNS: transient error` followed by `openssl-dev (no such package)` | The Alpine package indexes could not be fetched. Package operations retry up to five times, waiting 5, 10, 15, and 20 seconds between attempts. If failures persist, check DNS and repository access from Docker containers, correct Docker's DNS/network configuration, and rerun the build. |
| The full-image command reports `Docker build failed` | Check Docker's output above the message for the failing step. The script exits with an error without a Python traceback. |
| Snapshot retrieval fails or reaches its pagination limit | Check GitHub/GitLab access and rate limits, or supply all three source refs explicitly. Discovery errors never select `master` automatically. |

For toolchain builds, check Docker's output and confirm the resulting image with `docker image inspect yourname/dc-chain:16.2.0` (substitute your profile). If the Docker build fails, including while building GDB, the script reports the Docker exit code and exits with a nonzero status.

### Migrating from the Python scripts

Both script filenames remain available as compatibility entry points and print one migration notice to stderr when executed. Their original option spellings remain accepted through the same implementation. Interactive menus require a terminal; piped/CI invocations must now provide explicit refs and confirmation controls. They will remain for at least one release with the new CLI; a removal release has not yet been selected.

| Previous invocation or option | Preferred equivalent |
| --- | --- |
| `python build_dc_toolchain_image.py` | `dcdocker build dc-chain` |
| `python build_dc_kos_full_image.py` | `dcdocker build kos-image` |
| `--username` / `-u` | `--namespace` / `-u` |
| Toolchain `--use-gdb` | `--gdb` |
| Full-image `--profile` / `-p` | `--toolchain-tag` |
| `--kos-ports-branch` | `--kos-ports-ref` |
| Direct Docker context `./kos-ready/` | `./src/dcdocker/assets/kos-ready/` |

The compatibility policy is deliberate: the legacy scripts remain supported for
at least one compatibility release after the installed CLI migration. They are
not removed in the current migration work. Any later removal must be announced
in release notes, after users have had that compatibility window, and must
include a final pointer to the equivalent `dcdocker build` commands. The
legacy `kos-alpine/Dockerfile` follows the same approach and remains available
until a separate migration or removal release is approved.
| Docker arguments `base_image=dc-chain`, `dc_chain_version=16.2.0` | `base_image=maishuji/dc-chain:16.2.0` |

Old option spellings also work with the installed commands. The default base remains under `maishuji`; use `--base-image` to override it. The output namespace does not change the base. To customize the recipe, edit the canonical asset in a source checkout and use the editable installation or rebuild the tool installation. The old top-level `kos-ready/` directory has been removed.

---

## Limitations

GDB can be included with the flags above. Configuring a debugging session is not covered by these build scripts.
