# PRD: Sources Tab — Latest Commits of the Selected Refs

- **Status:** Accepted
- **Builds on:** [desktop-app.md](desktop-app.md), [source-origins-and-releases.md](source-origins-and-releases.md)
- **Decision record:** [ADR-0007](../adr/0007-sources-tab-commit-lists.md)

## Problem

A ref such as `25DEC26`, `v2.2.2` or `master` names a point in a repository,
but the desktop app cannot show what is inside it. To know which KOS,
kos-ports or GLdc changes an image will contain, a user opens three browser
tabs and finds the right repository (original or fork) by hand.

## Goal

Next to History, a **Sources** tab lists the newest commits of the three
selected refs, so the user can check the content of a ref before building.

## Users and scenarios

- Before a build: "Does `25DEC26` already contain the GLdc fix from last week?"
- After choosing `master`: "How old is the newest KOS commit?"
- After a typo: the tab says the ref does not exist, before any Docker build.

## Requirements

### Layout

- **L1** A tab titled **Sources**, after History. Its title gains `⚠` when a
  panel shows an error. Tooltip: "Latest commits inside the selected KOS,
  kos-ports and GLdc refs".
- **L2** Three panels stacked in a vertical splitter: KOS at the top, kos-ports
  in the middle, GLdc at the bottom. Equal stretch, never collapsed to nothing,
  sizes remembered in `desktop.json`.
- **L3** Each panel's vertical scrollbar is on the **left** side of its list.
- **L4** A panel header shows the source and ref, an `original` / `fork` badge,
  the repository (a link), the bold **newest commit date and time** with a
  relative age, the number of commits shown, and a ⟳ Reload button.
- **L5** Rows show Date (committer date, local time) | SHA (7 characters, fixed
  font) | Subject | Author. The newest commit is bold; merge commits are muted.
  The tooltip shows the full message, author and committer dates.
- **L6** Above the panels: a **Show** selector (25, 50 or 100 commits; default
  25; remembered) and a **Filter** box matching subject, author or SHA in all
  three panels.

### Behaviour

- **B1** Choosing a ref in a list loads its panel at once. Typing loads it
  600 ms after the last key, or at once when the field loses focus.
- **B2** Requests are made only while the tab is visible. A ref changed while
  the tab is hidden marks its panel stale; it loads when the tab is shown.
- **B3** A ref is checked locally first: an empty field shows a hint; an invalid
  name or a short commit ID shows a message and makes no request.
- **B4** One request per panel at a time. A result for a ref that is no longer
  selected is dropped, and the latest selection is loaded next.
- **B5** While loading, the panel's previous rows are greyed and a thin
  progress bar shows in its header; the first load says "Loading…".
- **B6** ⟳ on a panel, and View ▸ Refresh sources (Ctrl+R) for all three,
  bypass the cache.
- **B7** Rows: Enter or double-click opens the commit in the browser; the
  context menu offers Copy SHA, Copy short SHA, Copy subject and Open in
  browser; Ctrl+C copies the full SHA.
- **B8** With the Compiler toolchain build type, the tab explains that commit
  lists apply to Complete KOS image builds.

### Data, errors and cache

- **D1** Commits come from the repository the build would use (`auto` origin,
  ADR-0006), through a shallow Git fetch — no GitHub/GitLab API quota and no
  credentials (ADR-0007).
- **D2** An unknown ref says: “No branch, tag or commit named “X” in
  owner/repo. Check the spelling or use Discover.” Network failures name the
  host; a timeout says so.
- **D3** Results are cached in memory and on disk: a full commit ID forever, a
  release or dated snapshot 24 hours, `master` and other branches 5 minutes,
  an unknown ref 60 seconds (memory only). When a fetch fails and an older
  copy exists, the copy is shown with a note saying when it was fetched.

## Non-functional requirements

- **N1** The UI never blocks: fetches run off the UI thread.
- **N2** Theme colours only (palette roles), readable in System, Light, Dark
  and Cherry; the muted merge colour keeps a 4.5:1 contrast.
- **N3** Tests need no network, Git server or display: the fetcher is mocked
  and Qt runs offscreen.

## Out of scope

- Commits added since the previous snapshot; how far a fork is behind the
  original; the tag's own date; API tokens; the browser GUI.

## Acceptance

- Choosing `25DEC26`, `master` or `release/25DEC26` in the installed app shows
  its newest commits within a few seconds, with the newest date highlighted.
- A misspelled ref shows the D2 message and `⚠` in the tab title.
- `make lint`, `make test` and `make test-package` pass; CI is green.
