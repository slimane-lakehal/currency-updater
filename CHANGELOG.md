# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-22

First public release.

### Added
- Daily mode: upsert the latest Frankfurter rate of each currency into BigQuery.
- `--backfill --start YYYY-MM-DD [--end YYYY-MM-DD]` for historical loads.
- `--currencies` to restrict the loaded symbols.
- `--create-table` to create the (currency-clustered) target table.
- `--dry-run` to write `rates.csv` without BigQuery or credentials.
- Configuration through `BQ_PROJECT`, `BQ_DATASET` and `BQ_TABLE`.
- Unit tests, CI (tests, ruff, Docker build) and Dependabot.
- `Dockerfile` for Cloud Run Jobs.

[Unreleased]: https://github.com/OWNER/currency-updater/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/OWNER/currency-updater/releases/tag/v0.1.0
