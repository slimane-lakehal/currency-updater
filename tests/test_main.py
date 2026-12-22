from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

import main

NOW = datetime(2025, 1, 6, tzinfo=UTC)


def test_invert_rate():
    assert main.invert_rate(2.0) == Decimal("0.50000000")
    assert main.invert_rate(1.0856) == Decimal("0.92114959")


@pytest.mark.parametrize("bad", [0, -1.5])
def test_invert_rate_rejects_non_positive(bad):
    with pytest.raises(ValueError):
        main.invert_rate(bad)


def test_rows_from_response():
    payload = [{"date": "2025-01-03", "base": "EUR", "quote": "USD", "rate": 1.25}]
    assert main.rows_from_response(payload, NOW) == [
        {
            "currency": "USD",
            "rate_date": date(2025, 1, 3),
            "eur_rate": Decimal("0.80000000"),
            "fetched_at": NOW,
        }
    ]


def test_backfill_requires_start():
    with pytest.raises(SystemExit):
        main.parse_args(["--backfill"])


def test_start_without_backfill_is_rejected():
    with pytest.raises(SystemExit):
        main.parse_args(["--start", "2025-01-01"])


def test_dry_run_writes_csv(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        main,
        "fetch_latest",
        lambda t, c=None: main.rows_from_response(
            [{"date": "2025-01-03", "base": "EUR", "quote": "USD", "rate": 1.25}], t
        ),
    )
    main.main(["--dry-run"])
    assert "USD,2025-01-03,0.80000000" in (tmp_path / "rates.csv").read_text()
