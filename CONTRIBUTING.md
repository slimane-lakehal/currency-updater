# Contributing

Thanks for your interest! Bug reports, fixes and small improvements are welcome.

## Setup

Requires Python 3.12 (see `.python-version`).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
```

## Before opening a pull request

```bash
pytest                      # tests, no network or GCP access needed
ruff check .                # lint
ruff format .               # formatting
```

CI runs the same checks, plus a Docker build.

## Guidelines

- Open an issue first for anything bigger than a small fix, so we can agree on the approach.
- Keep pull requests focused: one logical change each.
- Add or update tests for behaviour changes. Network and BigQuery calls should be mocked.
- Keep the upsert idempotent: re-running must never create duplicates.
- Add a line under `[Unreleased]` in `CHANGELOG.md` for user-visible changes.
- Commit messages: short imperative subject, preferably [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `ci:`, `test:`, `chore:`).

## Reporting bugs

Include the command you ran, the full log output (remove project names if you wish) and your Python version.
