# ADR-0004: Build logs, failure summaries and history

- **Status:** Proposed
- **Date:** 2026-12-20
- **Context document:** [Desktop application PRD](../prd/desktop-app.md)

## Context

A KOS image build runs for a long time and can fail in several layers: Git
fetches, Alpine packages, the toolchain compile, kos-ports, or GLdc. Today the
job keeps only its last 2000 lines in memory. Nothing is written to disk, and
the user has to scroll to find the error. The maintainer wants to be notified
of every build result and to catch build issues reliably.

Docker BuildKit's plain output has a stable shape:

- Each step is a numbered block: `#12 [stage 4/9] RUN make -C /opt/kos`.
- Step failures appear as `#12 ERROR: process "..." did not complete
  successfully: exit code: 2`.
- A final `ERROR: failed to solve: ...` line describes the failure.

Compilers and Make print `error:` and `make: *** ... Error N`; Git prints
`fatal:`.

## Decision (proposed)

Add these to the UI-neutral job layer (`dcdocker.jobs`, see ADR-0003), so every
front end gets them.

1. **Full log file per build.**
   - Path: `$XDG_STATE_HOME/dcdocker/builds/<UTC timestamp>-<build type>-<image slug>.log`
     (default `~/.local/state/dcdocker/builds/`).
   - The job writes every line, untrimmed, as it arrives.
   - Header: dcdocker version, build type, inputs, resolved image and command,
     and source refs when known.
   - Footer: state, exit code, duration and the failure summary.
   - Docker runs with `--progress=plain` so the log has the step structure.
2. **Failure summary**, computed when a build fails and stored with the job:
   - the **exit code**
   - the **failing step**: the last BuildKit step header whose number matches
     an `#N ERROR` line, or else the last step header seen
   - an **error excerpt**: lines matching `ERROR`, `error:`, `fatal:`,
     `make: *** `, and `failed to solve`, with 3 lines of context, at most 40
     lines; plus the last 20 lines of output when nothing matched
   - a **headline**: the first matching error line, used in notifications
   
   The patterns only highlight lines. The exit code and the last lines are
   always included, so an unknown failure shape still produces a useful
   summary.
3. **History index.**
   - A small JSON-lines file, `builds/history.jsonl`, with one record per
     finished build: id, times, type, image, state, exit code, headline and
     log path.
   - Written with an atomic append; corrupt lines are skipped when read.
4. **Retention.** Keep the newest 50 logs and at most 200 MB. Prune when a
   build starts, never deleting the log of the build being shown or run.
5. **No secrets in logs.** Build inputs contain no credentials today. The
   header records only the fields in the build spec, and a test makes sure that
   environment variables are not written.

## Consequences

- Every front end can show *Open log*, *Copy error* and a history list using
  the same data. The CLI can print the log path when a build fails.
- Disk use is bounded and visible in one folder.
- `--progress=plain` changes the CLI's live output from the interactive
  BuildKit view to plain step lines. If that is unwanted, the CLI can keep its
  default and only GUI jobs use plain mode.
- The summary patterns need fixtures from real failures (toolchain compile,
  kos-ports fetch, apk), kept under `tests/fixtures/build-logs/`.
