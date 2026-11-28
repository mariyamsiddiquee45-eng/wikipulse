# Changelog

All notable changes to WikiPulse. Generated from conventional commits with git-cliff.
## [Unreleased]

- Add a status page with archive coverage and publication warnings.
- Add an RSS feed, per-day and per-article CSV downloads, and prerendered route metadata.
- Add routes for archive browsing and structured data for article and event pages.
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

