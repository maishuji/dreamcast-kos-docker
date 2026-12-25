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
  cannot select them today.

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
| O1 | Each source is fetched from an *origin*, `original` or `fork`. With no explicit origin it follows the ref: `master` and release tags (`vX.Y.Z`) use the original; dated snapshots (`DDMMMYY`, GLdc `release/DDMMMYY`) and every other branch, tag or commit use the fork, as today. |
| O2 | `dcdocker build kos-image` accepts `--kos-origin`, `--kos-ports-origin` and `--gldc-origin` with `original`, `fork` or `auto` (default, O1). The service API, the desktop app and the browser GUI pass the same values. |
| O3 | The Docker recipe receives origins, not URLs, as build arguments (`kos_origin`, `kosports_origin`, `gldc_origin`, default `auto`). Only the six repositories above can be built. A direct `docker build` without the arguments follows O1. |
| O4 | The plan shows each source's repository. The recorded provenance in the image already holds the repository and stays unchanged. |
| O5 | Generated image tags stay readable: a release ref appears as is (`16.2.0-gdb-v2.2.2-kpv2.2.2`), `master` still gives `latest`, snapshots are unchanged. When an explicit origin differs from O1, the tag gains the existing `-r<digest>` discriminator, computed over refs and origins, so `master` from the fork never reuses the tag of `master` from the original. |

### Release discovery

| ID | Requirement |
| --- | --- |
| R1 | KOS and kos-ports discovery also lists the original repository's release tags (`vX.Y.Z`), newest version first. GLdc lists no releases: its only tags (`1.0`, `1.1`) date from 2019 and do not build with current KOS. |
| R2 | Discovered entries carry their origin. Order: `master` (original), then original releases, then fork snapshots, newest first within each group. |
| R3 | The desktop and browser choice lists show the groups under non-selectable headings, *Original releases* and *Fork snapshots*, with `master` above them labelled as the original's moving branch. |
| R4 | Interactive `dcdocker build` asks first for *master*, *original releases* or a snapshot year. `dcdocker list snapshots` prints the origin of each entry. |
| R5 | A failed release lookup does not hide fork snapshots, or the reverse: each group reports its own error, and discovery fails only when both fail. |

### Compatibility

| ID | Requirement |
| --- | --- |
| C1 | Before a build, the plan warns when the selected kos-ports ref uses `recipe.mk` ports but the selected KOS ref has no `KOS_SYSROOT` (KOS older than v2.2.3), for example KOS `v2.2.2` with kos-ports `25DEC26`. The check reads two files through the hosting APIs; when it cannot run, the plan says so and the build proceeds. It never blocks a build. |

### Non-functional

| ID | Requirement |
| --- | --- |
| N1 | Existing commands keep working: explicit snapshot and branch refs build from the same repositories as before. Only `master` changes origin. |
| N2 | Catalog caching, pagination limits and error messages follow the existing discovery rules. |
| N3 | Each milestone is verified with unit tests and, for S1, a real image build from original `master`. |

## Out of scope

- Arbitrary repository URLs. Users who need another fork use `--base-image`
  and a custom recipe.
- GLdc release tags (R1).
- Changing the toolchain (`dc-chain`) source, which already uses the original
  KallistiOS repository.

## Milestones

| Milestone | Scope |
| --- | --- |
| S1 | Origins: O1–O5, `master` from the original repositories. |
| S2 | Release discovery: R1–R5 in the CLI, the service, the desktop app and the browser GUI. |
| S3 | Compatibility warning: C1. |
