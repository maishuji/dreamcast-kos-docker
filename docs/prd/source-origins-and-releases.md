# PRD: Original Repositories and Release Tags

- **Status:** Accepted
- **Builds on:** [desktop-app.md](desktop-app.md)
- **Decision record:** [ADR-0006](../adr/0006-source-origins.md)

## Problem

Every KOS image is built from the maintainer's forks: `maishuji/KallistiOS`,
`maishuji/kos-ports` and `quentin.cartier.dev/GLdc`. The forks exist to publish
**dated snapshots** (`25DEC26`, `release/25DEC26`), tested combinations of the
three sources.

- `master` also comes from the forks. A fork's `master` is only as current as
  its last sync with the original repository, which a user cannot see.
- The original repositories publish **release tags** (`v2.2.2` for KOS and
  kos-ports). These are coarser and longer-lived than snapshots, and users
  cannot select them in any menu today.

## Goal

Build `master` and release tags from the original repositories, keep dated
snapshots on the forks, and show releases and snapshots as distinct choices.

## Repositories

| Source | Original | Fork |
| --- | --- | --- |
| KOS | `github.com/KallistiOS/KallistiOS` | `github.com/maishuji/KallistiOS` |
| kos-ports | `github.com/KallistiOS/kos-ports` | `github.com/maishuji/kos-ports` |
| GLdc | `gitlab.com/simulant/GLdc` | `gitlab.com/quentin.cartier.dev/GLdc` |

## Requirements

### Origins

| ID | Requirement |
| --- | --- |
| O1 | Each source is fetched from an *origin*, `original` or `fork`. The default origin, `auto`, follows the ref: `master` and release tags (`vX.Y.Z`) use the original; dated snapshots (`DDMMMYY`, GLdc `release/DDMMMYY`) and every other branch, tag or commit use the fork, as today. |
| O2 | `dcdocker build kos-image` and the service API accept `--kos-origin`, `--kos-ports-origin` and `--gldc-origin` (`kos_origin`, `kos_ports_origin`, `gldc_origin`) with `original`, `fork` or `auto`. The desktop app and the browser GUI have no origin control: every entry they discover resolves to its own origin under `auto` (R2), and typed refs follow O1. |
| O3 | The Docker recipe receives origins, not URLs, as build arguments (`kos_origin`, `kosports_origin`, `gldc_origin`, default `auto`), for the KOS and kos-ports checkouts and for GLdc. Only the six repositories above can be built. A direct `docker build` without the arguments follows O1. The recipe's default kos-ports ref becomes `master`. |
| O4 | The plan shows each source's repository. The build record stores the requested and resolved origin of each source. When build metadata is recorded (`--metadata-file`), dcdocker compares the repository recorded inside the image with the resolved one, and a mismatch fails the build like a commit mismatch does today. |
| O5 | Generated image tags stay readable. `master` still gives `latest`; snapshots are unchanged; KOS and kos-ports release refs join the readable names (`16.2.0-gdb-v2.2.2-kpv2.2.2`), so they lose the `-r<digest>` they get today. Every other ref keeps its current tag, digest included. The resolved origins enter the digest only when an explicit origin differs from the `auto` result, so `master` from the fork never reuses the tag of `master` from the original. |

### Release discovery

| ID | Requirement |
| --- | --- |
| R1 | KOS and kos-ports discovery also lists the original repository's release tags (`vX.Y.Z`), newest version first by numeric comparison (`v2.10.0` above `v2.2.2`). GLdc lists no releases: its only tags (`1.0`, `1.1`) date from 2019 and do not build with current KOS. |
| R2 | Discovered entries carry their origin and kind: `master` (`branch`, original), releases (`release`, original), snapshots (`tag`, or `branch` for GLdc, fork). Order: `master`, releases, snapshots, newest first within each group. For every source, `master` is listed without a request, as KOS and kos-ports do today; GLdc no longer lists the fork's `master`. |
| R3 | The desktop choice lists show the groups under non-selectable headings, *Original releases* and *Fork snapshots*, with `master` above them labelled as the original's moving branch. The browser GUI keeps its free-text fields with suggestions, which cannot hold headings; there, each suggestion is labelled with its group instead. |
| R4 | Interactive `dcdocker build` asks first for *master*, *original releases* or a snapshot year. `dcdocker list snapshots` prints the origin of each entry. |
| R5 | Releases and snapshots are fetched and cached separately. Discovery returns the entries of every group that succeeded plus one error message per failed group, and fails only when every group fails. The desktop app reports a failed group in the status bar and still shows the other; its offline fallback works per group. |

### Compatibility

| ID | Requirement |
| --- | --- |
| C1 | Before a build starts, dcdocker warns when the selected kos-ports ref uses `recipe.mk` ports but the selected KOS ref has no `KOS_SYSROOT` (KOS older than v2.2.3), for example KOS `v2.2.2` with kos-ports `25DEC26`. The check reads, from each source's resolved repository at the selected ref, `libGL/recipe.mk` in kos-ports and `env/environ_base.sh` (or, before 2026, `environ_base.sh`) in KOS. It runs after the offline plan, never inside it: the desktop app runs it in the background after *Preview plan*, and again when *Build* is pressed, before Docker starts (the build waits for the check, which reads up to three files with a 10-second timeout each, and on a warning the app asks whether to build anyway; amended 2026-12-26 after a warning shown only in the status bar was missed), and the CLI runs it before the final confirmation, not with `--dry-run`. It uses raw-file downloads, not the rate-limited API. When it cannot run, it says so; it never blocks a build. |

### Non-functional

| ID | Requirement |
| --- | --- |
| N1 | Only `master` and release (`vX.Y.Z`) refs change repository and, for releases, image tag. Explicit snapshots, branches and commits build from the same repositories, with the same tags, as before. |
| N2 | Catalog caching, pagination limits and error messages follow the existing discovery rules. Desktop and browser Discover refresh every group; `dcdocker list` and shell completion keep the one-hour cache. |
| N3 | Each milestone updates the README and is verified with unit tests; S1 also with a real image build from original `master`. |

## Out of scope

- Arbitrary repository URLs. Users who need another fork use `--base-image`
  and a custom recipe.
- GLdc release tags (R1).
- Origin controls in the desktop app and the browser GUI (O2).
- Changing the toolchain (`dc-chain`) source, which already uses the original
  KallistiOS repository.

## Milestones

| Milestone | Scope |
| --- | --- |
| S1 | Origins: O1–O5, `master` from the original repositories, recipe default kos-ports `master`. |
| S2 | Release discovery: R1–R5 in the service, the CLI, the desktop app and the browser GUI. |
| S3 | Compatibility warning: C1. |
