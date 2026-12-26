# Changelog

All notable changes to WikiPulse. Generated from conventional commits with git-cliff.
## [Unreleased]

- Check edition freshness and missing archive dates at `/status`. Follow live
  model comparisons separately from retrospective tests at `/accuracy`.
- Run independent local checks, historical downloads, encrypted backups and
  weekly benchmarks. Restore prior releases or package a website without uploading it.

- Inspect the original dated forecasts, skipped days, breakout misses and model
  comparisons on the Forecast accuracy page.
- Use longer seasonal histories, activity in other languages, current events and
  upcoming fixtures and releases. The watchlist can now decline to recommend a page.

- Pause and resume playback, change speed, discover a random date and choose a
  white or AMOLED-black reader with original illustrated topics.
- Check daily data every two hours, resume historical downloads and browse
  separate desktop and all-access rankings with explicit coverage and gaps.
- Compare advance forecast errors with copying the last count. Exclude test
  dates before page selection from new watchlist replays.
- Follow a dated watchlist, compare one-, three- and seven-day outlooks with real
  counts, and explore possible news, connected pages and other language editions.
- Keep advance picks separate from replays and show the hits, misses and delayed counts.
- Browse d(wikipedia)/dt by topic or date, replay the archive, inspect a story’s
  possible sources and compare up to three histories, including gaps.
- Explore later counts and expected ranges for the local follow-up sample.
- Compare forecasts, alerts and article classifiers offline without changing labels.
- Rank by excess views and distinguish continued interest from repeated traffic peaks.
- Review real Wikipedia spikes in a local labeling site with keyboard choices, notes and undo.
- Add a 404 page and canonical and social metadata for archive routes.
- Fetch candidate history and article summaries with bounded concurrency.
- Make inline links distinguishable without relying on color.
- Fix daily-header overflow on narrow screens.
- Publish partial exports with warnings instead of blocking on one source failure.
- Fail closed when no export exists; require an explicit fixture build.
- Accept a bounded staleness window for production builds.
- Report archive coverage gaps in the published status.
- Allow backfills to skip missing edit analytics without failing.
- Add a guarded daily publication command for real Wikimedia exports.
- Add a light-only archive dashboard with sortable rankings and date-aware traffic charts.
- Replace pretrained grouping with deterministic same-day title matching.
- Add a date-held-out pageview forecasting benchmark and publish its evaluation summary.

## [v0.11.0] - 2026-11-26

### Build

- Add CPU pipeline and preview containers

## [v0.10.0] - 2026-11-26

### CI

- Add browser and Lighthouse jobs


### Documentation

- Add architecture, methods, runbook and contract

## [v0.9.0] - 2026-11-26

### Bug fixes

- **pipeline:** End extracts at sentence boundaries


### Performance

- **web:** Stabilize first paint and add release gates

## [v0.8.0] - 2026-11-26

### Features

- **web:** Build the WikiPulse static site

## [v0.7.0] - 2026-11-26

### Features

- **schema:** Add validated static export

## [v0.6.0] - 2026-11-26

### Features

- **ml:** Add embeddings and event clustering

## [v0.5.0] - 2026-11-26

### Features

- **ml:** Add classifier training and evaluation

## [v0.4.0] - 2026-11-26

### Features

- **pipeline:** Add labeling tool and label contract

## [v0.3.0] - 2026-11-26

### Features

- **pipeline:** Add features and rule-based detector

## [v0.2.0] - 2026-11-26

### Features

- **pipeline:** Add candidate selection and history

## [v0.1.0] - 2026-11-26

### Chores

- Tighten gitignore and add docs index


### Features

- **pipeline:** Add cached resumable ingestion

## [v0.0.0] - 2026-11-26

### Build

- **pipeline:** Add pyproject with uv, ruff, mypy and pytest

- **web:** Scaffold Vite React TypeScript app


### CI

- Add lint, type-check and test workflow

- Add pull request template and dependabot


### Chores

- Initialize repository layout and gitignore

- Add project-scoped ponytail skill

- Add pre-commit hooks and commitlint


### Documentation

- Add build prompt and verified data sources

- Add AGENTS.md and README skeleton

- Add changelog for phase 0

