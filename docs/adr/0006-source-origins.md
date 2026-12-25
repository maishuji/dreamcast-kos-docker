# ADR-0006: Source origins chosen by ref, passed as names

- **Status:** Accepted
- **Date:** 2026-12-25
- **Context document:** [Original repositories and release tags PRD](../prd/source-origins-and-releases.md)

## Context

The KOS image recipe hard-codes the fork URLs for KOS and kos-ports, and
`source_build.py` hard-codes the GLdc fork. A build input is only a ref
string per source, such as `master`, `25DEC26` or a commit ID. We now need two
repositories per source, so each ref must map to exactly one repository,
without breaking existing commands and without letting a build argument point
the image at any URL.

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
  `fork`. This keeps every existing non-`master` command on the repository it
  used before. The rule lives in one pure function in `dcdocker.sources`,
  and `source_build.py` repeats it for direct `docker build` runs. A shared
  table test keeps the two in step.
- **Repository table:** `dcdocker.defaults` holds the six repositories.
  `source_build.py` holds the same table for use inside the image, checked by
  a test. An unknown origin name fails the build.
- **Build arguments:** `kos_origin`, `kosports_origin` and `gldc_origin`,
  default `auto`. The recipe calls `source_build.py checkout-source <source>
  <origin> <ref> <path>`, which resolves and prints the repository before
  fetching.
- **Catalog entries:** discovery entries gain `origin` and a `release` kind
  next to the existing `branch` and `tag` kinds. Release and snapshot
  catalogs are fetched and cached separately, under their own API URLs, so a
  failure in one does not hide the other.
- **Image tags:** release refs join the readable names. The `-r<digest>`
  discriminator also covers origins when an explicit origin differs from the
  `auto` result.

## Consequences

- `master` builds follow the original repositories at once, and an image
  records which repository each source came from.
- A commit that exists only in the original repository needs
  `--<source>-origin original`, because unknown refs default to the fork.
- Adding a repository means extending two small tables and their test, not
  the recipe.
- Discovery makes one request per group for each source. Desktop Discover
  always refreshes both; the CLI keeps its one-hour cache.
