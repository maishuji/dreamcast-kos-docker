# ADR-0006: Source origins chosen by ref, passed as names

- **Status:** Accepted
- **Date:** 2026-12-25
- **Context document:** [Original repositories and release tags PRD](../prd/source-origins-and-releases.md)

## Context

The KOS image recipe hard-codes the fork URLs for KOS and kos-ports, and
`source_build.py` hard-codes the GLdc fork in `GLDC_REPOSITORY`, used by both
GLdc pinning paths. A build input is only a ref string per source, such as
`master`, `25DEC26` or a commit ID. We now need two repositories per source,
so each ref must map to exactly one repository, without breaking existing
commands and without letting a build argument point the image at any URL.

Options considered:

1. **Prefix the ref** (`original:v2.2.2`). Explicit, but every existing ref,
   menu and image tag rule would have to learn the prefix, and refs with a
   colon would become ambiguous.
2. **Pass repository URLs as build arguments.** Flexible, but it opens the
   recipe to any repository and needs URL validation on every client.
3. **Keep the ref as is, add an origin per source** (`original`, `fork`,
   `auto`), resolved from the ref when `auto`. Only names cross the Docker
   boundary; the recipe maps them to a fixed table.

## Decision

Use option 3.

- **Rule for `auto`:** `master` and `vX.Y.Z` tags resolve to `original`; all
  other refs, including dated snapshots, branches and commit IDs, resolve to
  `fork`. Only `master` and release refs therefore change repository. Today
  `v2.2.2` is fetched from the fork's copy of the tag; it now comes from the
  original, and its generated image tag drops the `-r<digest>` suffix. The
  rule lives in one pure function in `dcdocker.sources`; `source_build.py`
  repeats it for direct `docker build` runs, and a shared table test keeps the
  two in step.
- **Repository table:** `dcdocker.defaults` holds the six repositories, plus
  the new catalog URLs `KOS_RELEASES_URL` and `KOS_PORTS_RELEASES_URL` (the
  original repositories' tag APIs). `source_build.py` holds the same
  repository table, checked by a test. An unknown origin name fails the build.
- **Build arguments:** `kos_origin`, `kosports_origin` and `gldc_origin`,
  default `auto`. The recipe calls:
  - `source_build.py checkout-source <kos|kos_ports> <origin> <ref> <path>`,
    which resolves and prints the repository before fetching;
  - `source_build.py prepare-gldc <ports> <origin> <ref>`, which passes the
    resolved repository to both GLdc paths: the per-port Makefile path
    (`override GIT_REPOSITORY`) and the `recipe.mk` path (`libGL_GIT_REPO`).
    Both selection files store the repository.
- **Verification:** the build record stores the requested and resolved origin
  of each source. With `--metadata-file`, the host compares the repository recorded
  in the image's `sources.json` with the resolved one, as it already compares
  commits.
- **Catalog entries:** entries gain `origin` and a `release` kind next to the
  existing `branch` and `tag` kinds. Releases are a separate catalog under
  their own URL, so the cache needs no version bump and a failure in one group
  does not hide the other. Discovery returns `{"entries": [...], "errors":
  {"releases": ..., "snapshots": ...}}`, where a group's error is `null` when
  it succeeded. Release versions sort numerically.
- **`master` entries:** every source lists `master` (original) without a
  request. GLdc stops listing the fork's `master` branch.
- **Image tags:** KOS and kos-ports release refs join `master` and snapshots
  as readable names. The `-r<digest>` input stays the three refs, so existing
  tags do not change; the resolved origins are added to it only when an
  explicit origin differs from the `auto` result.
- **Compatibility check:** a separate network call after the offline plan,
  reading raw files (not the API) from each resolved repository. It only warns.

## Consequences

- `master` builds follow the original repositories at once, and an image
  records which repository each source came from.
- A commit that exists only in the original repository, such as one recorded
  from an original `master` build, needs `--<source>-origin original` to be
  rebuilt, because unknown refs default to the fork.
- Adding a repository means extending two small tables and their test, not
  the recipe.
- Discovery makes one request per group for each source. Desktop and browser
  Discover refresh every group; `dcdocker list` and shell completion keep the
  one-hour cache, and the interactive CLI menus fetch live, as today.
