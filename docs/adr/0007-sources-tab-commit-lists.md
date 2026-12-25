# ADR-0007: Commit lists from a shallow Git fetch, loaded on selection

- **Status:** Accepted
- **Date:** 2026-12-26
- **Context document:** [Sources tab PRD](../prd/desktop-sources-tab.md)

## Context

The Sources tab lists the newest 25–100 commits of three refs, from GitHub
(KOS, kos-ports) and GitLab (GLdc). It reloads whenever the user picks a ref.

Options considered for the data:

1. **REST APIs** (`/repos/{o}/{r}/commits?sha=ref`, GitLab
   `/projects/{id}/repository/commits`). Two code paths, and the GitHub
   unauthenticated limit is 60 requests per hour per IP, shared with Discover.
   A few ref changes would exhaust it.
2. **API with a token.** 5,000 requests per hour, but a secret to store and
   explain for a read-only feature on public repositories.
3. **Shallow Git fetch over HTTPS**: `git fetch --depth=N --filter=tree:0
   --no-tags <repository> <ref>` into a temporary bare repository, then `git
   log -n N --format=…` on `FETCH_HEAD`. Measured: 1.2 s and about 140 KB for
   25 KOS commits. The Git protocol has no API quota, needs no credentials for
   public repositories, and works the same on GitHub and GitLab, for branches,
   tags and full commit IDs.

Options considered for the left scrollbar (PRD L3):

1. `setLayoutDirection(RightToLeft)` on the view: moves the bar but also
   mirrors columns and text alignment.
2. **An external `QScrollBar`** beside the view, kept in step with the view's
   own (hidden) bar.

## Decision

- **Data:** option 3. `dcdocker.commits` runs Git with
  `GIT_TERMINAL_PROMPT=0` (a missing repository fails instead of asking for a
  password) and the 30-second request timeout. Records are separated with
  `%x1e` and fields with `%x1f`, so any subject or body parses safely. The
  temporary repository is deleted after each fetch; only the parsed commits
  are kept.
- **Errors:** Git's stderr is mapped to user wording: `couldn't find remote
  ref` and `not our ref` → unknown ref (with a hint for short commit IDs);
  `Could not resolve host` / `unable to access` → cannot reach the host;
  `could not read Username` → repository not found or private; a missing
  `git` executable → "Git is not installed".
- **Cache:** results are keyed by repository, ref and count, kept in memory
  and in `$XDG_CACHE_HOME/dcdocker/commits-<digest>.json`. Time to live
  depends on how fast a ref can move: full commit ID forever; `vX.Y.Z` and
  dated snapshots (`DDMMMYY`, `release/DDMMMYY`) 24 hours; other branches,
  including `master`, 5 minutes; unknown refs 60 seconds in memory. Reload
  and Ctrl+R bypass it. A failed fetch falls back to any older disk copy,
  labelled with its age.
- **Loading:** automatic on selection (PRD B1–B4): a combo choice loads at
  once, typing is debounced by 600 ms, and nothing is fetched while the tab
  is hidden. Each panel has at most one fetch in flight; results carry their
  (ref, count) and are dropped when they no longer match. A ref is validated
  locally before any request.
- **Scrollbar:** option 2. The view's bar is `ScrollBarAlwaysOff`; the
  external bar copies its range and page step (`rangeChanged`) and the two
  `valueChanged` signals drive each other, guarded against loops.
- **Placement:** `dcdocker.commits` holds the Qt-free fetcher, parser, cache
  and wording (unit tested without a display); `dcdocker.desktop.sources_tab`
  holds the widgets; `controller` exposes the call used by the window.

## Consequences

- No quota is spent, so automatic loading on every selection is safe.
- `git` ≥ 2.19 (for `--filter`) must be installed; it already is for builds.
  Servers that ignore `--filter` still answer, with a larger download.
- A full commit ID is fetchable on GitHub and GitLab; a short commit ID is not
  (the Git protocol has no prefix lookup), so the tab asks for the full ID.
- Committer dates are shown, so rebased snapshots show when they were
  assembled; the author date remains in the tooltip.
- The tab is desktop-only; the browser GUI and CLI are unchanged.
