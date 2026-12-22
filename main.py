"""currency-updater: keep a BigQuery table of daily EUR exchange rates up to date.

Rates come from `Frankfurter <https://frankfurter.dev>`_ (v2 API, free, no API
key, ECB-backed, with history) and are upserted into BigQuery with an
idempotent ``MERGE``, so the job can be re-run at any time without creating
duplicates.

Rates are stored as **EUR per 1 unit of foreign currency** (``eur_rate``), i.e.
the inverse of what Frankfurter returns, so converting an amount to EUR is a
plain multiplication::

    amount_eur = amount * eur_rate

Modes
-----
daily (default)
    Fetch the latest published rate of every currency (a few dozen rows).
backfill (``--backfill --start YYYY-MM-DD [--end YYYY-MM-DD]``)
    Load a historical range with a single call to Frankfurter's range endpoint.

Configuration (environment variables)
-------------------------------------
BQ_PROJECT   Google Cloud project that owns the dataset (required, except
             with ``--dry-run``).
BQ_DATASET   Target dataset (required, except with ``--dry-run``).
BQ_TABLE     Target table name (default: ``currency_rates``).

Authentication uses Application Default Credentials (``gcloud auth
application-default login`` locally, the service account on Cloud Run).

Examples
--------
::

    python main.py --create-table              # first run: create table + load latest
    python main.py                             # daily run
    python main.py --currencies USD,GBP,CHF    # only some currencies
    python main.py --backfill --start 2024-01-01 --currencies USD,GBP
    python main.py --dry-run                   # no BigQuery, writes rates.csv
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import sys
from datetime import UTC, date, datetime
from decimal import Decimal

import requests
from google.cloud import bigquery
from google.cloud.bigquery.schema import SchemaField

logger = logging.getLogger("currency-updater")

FRANKFURTER_BASE = "https://api.frankfurter.dev/v2"
HTTP_TIMEOUT_S = 30
DEFAULT_TABLE = "currency_rates"

# A long backfill is tens of thousands of rows; sending them all in one
# ``UNNEST(@rows)`` query exceeds BigQuery's request size limit (~10 MB).
# Rows are therefore merged in batches, each batch being independently
# idempotent, so a partial re-run after a failure duplicates nothing.
UPSERT_BATCH_SIZE = 5000

# eur_rate = 1 / frankfurter_rate, quantized to 8 decimals (fits BigQuery
# NUMERIC, which holds 9). Round the *converted amount* downstream, not the rate.
EUR_RATE_DECIMALS = Decimal("0.00000001")

SCHEMA: list[SchemaField] = [
    bigquery.SchemaField("currency", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("rate_date", "DATE", mode="REQUIRED"),
    bigquery.SchemaField("eur_rate", "NUMERIC", mode="REQUIRED"),
    bigquery.SchemaField("fetched_at", "TIMESTAMP", mode="REQUIRED"),
]

_MERGE_QUERY = """
    merge `{table}` as target
    using unnest(@rows) as source
    on target.currency = source.currency and target.rate_date = source.rate_date
    when matched then
        update set eur_rate = source.eur_rate, fetched_at = source.fetched_at
    when not matched then
        insert (currency, rate_date, eur_rate, fetched_at)
        values (source.currency, source.rate_date, source.eur_rate, source.fetched_at)
"""


# --------------------------------------------------------------------------- #
# Fetching & transforming
# --------------------------------------------------------------------------- #
def invert_rate(rate_vs_eur: float) -> Decimal:
    """Convert "X per 1 EUR" into "EUR per 1 X".

    Uses :class:`~decimal.Decimal` (via ``str``) to avoid binary float noise.

    Raises:
        ValueError: if ``rate_vs_eur`` is zero or negative.
    """
    if rate_vs_eur <= 0:
        raise ValueError(f"Invalid Frankfurter rate (<= 0): {rate_vs_eur}")
    return (Decimal(1) / Decimal(str(rate_vs_eur))).quantize(EUR_RATE_DECIMALS)


def rows_from_response(payload: list[dict], fetched_at: datetime) -> list[dict]:
    """Turn a Frankfurter v2 response into table rows.

    The v2 response is a flat array of ``{date, base, quote, rate}`` objects,
    one per (currency, date).
    """
    return [
        {
            "currency": entry["quote"],
            "rate_date": date.fromisoformat(entry["date"]),
            "eur_rate": invert_rate(entry["rate"]),
            "fetched_at": fetched_at,
        }
        for entry in payload
    ]


def _get_rates(
    params: dict[str, str], currencies: list[str] | None, fetched_at: datetime
) -> list[dict]:
    if currencies:
        params = {**params, "quotes": ",".join(currencies)}
    resp = requests.get(
        f"{FRANKFURTER_BASE}/rates",
        params={"base": "EUR", **params},
        timeout=HTTP_TIMEOUT_S,
    )
    resp.raise_for_status()
    return rows_from_response(resp.json(), fetched_at)


def fetch_latest(
    fetched_at: datetime, currencies: list[str] | None = None
) -> list[dict]:
    """Latest published rate for every currency (or only ``currencies``)."""
    return _get_rates({}, currencies, fetched_at)


def fetch_range(
    start: date,
    end: date,
    fetched_at: datetime,
    currencies: list[str] | None = None,
) -> list[dict]:
    """All published rates between ``start`` and ``end`` (inclusive).

    One range call rather than a request per day. There is one entry per
    (currency, publication date), so weekends and holidays produce no rows:
    join "as of" (latest rate <= order date) when converting.
    """
    return _get_rates(
        {"from": start.isoformat(), "to": end.isoformat()}, currencies, fetched_at
    )


# --------------------------------------------------------------------------- #
# BigQuery
# --------------------------------------------------------------------------- #
def ensure_table(client: bigquery.Client, table_id: str) -> None:
    """Create the target table if it does not exist (no-op otherwise)."""
    table = bigquery.Table(table_id, schema=SCHEMA)
    table.clustering_fields = ["currency"]
    client.create_table(table, exists_ok=True)
    logger.info("Table %s is ready", table_id)


def _rows_query_param(rows: list[dict]) -> bigquery.ArrayQueryParameter:
    return bigquery.ArrayQueryParameter(
        "rows",
        "STRUCT",
        [
            bigquery.StructQueryParameter(
                None,
                bigquery.ScalarQueryParameter("currency", "STRING", row["currency"]),
                bigquery.ScalarQueryParameter("rate_date", "DATE", row["rate_date"]),
                bigquery.ScalarQueryParameter("eur_rate", "NUMERIC", row["eur_rate"]),
                bigquery.ScalarQueryParameter(
                    "fetched_at", "TIMESTAMP", row["fetched_at"]
                ),
            )
            for row in rows
        ],
    )


def upsert_rows(client: bigquery.Client, table_id: str, rows: list[dict]) -> None:
    """MERGE ``rows`` into ``table_id`` on (currency, rate_date), in batches."""
    if not rows:
        logger.warning("No rows to write (empty Frankfurter response?)")
        return

    query = _MERGE_QUERY.format(table=table_id)
    for i in range(0, len(rows), UPSERT_BATCH_SIZE):
        batch = rows[i : i + UPSERT_BATCH_SIZE]
        config = bigquery.QueryJobConfig(query_parameters=[_rows_query_param(batch)])
        client.query(query, job_config=config).result()
        logger.info(
            "Upserted %d/%d rows into %s",
            min(i + UPSERT_BATCH_SIZE, len(rows)),
            len(rows),
            table_id,
        )


def write_csv(rows: list[dict], path: str) -> None:
    """Dump rows to a CSV file (used by ``--dry-run``)."""
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["currency", "rate_date", "eur_rate", "fetched_at"]
        )
        writer.writeheader()
        writer.writerows(rows)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Upsert daily EUR exchange rates (Frankfurter) into BigQuery.",
    )
    parser.add_argument(
        "--backfill",
        action="store_true",
        help="load a historical range instead of the latest rates (needs --start)",
    )
    parser.add_argument(
        "--start",
        type=date.fromisoformat,
        metavar="YYYY-MM-DD",
        help="first date of the backfill",
    )
    parser.add_argument(
        "--end",
        type=date.fromisoformat,
        metavar="YYYY-MM-DD",
        help="last date of the backfill (default: today, UTC)",
    )
    parser.add_argument(
        "--currencies",
        type=lambda v: [c.strip().upper() for c in v.split(",") if c.strip()],
        metavar="USD,GBP,...",
        help="only load these currencies (default: everything Frankfurter "
        "publishes, ~200 symbols including crypto and metals)",
    )
    parser.add_argument(
        "--create-table",
        action="store_true",
        help="create the BigQuery table first if it does not exist",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="skip BigQuery and write the rates to rates.csv instead",
    )
    args = parser.parse_args(argv)

    if args.backfill and args.start is None:
        parser.error("--backfill requires --start YYYY-MM-DD")
    if not args.backfill and (args.start or args.end):
        parser.error("--start/--end only make sense with --backfill")
    return args


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    args = parse_args(argv)
    fetched_at = datetime.now(UTC)

    try:
        if args.backfill:
            end = args.end or fetched_at.date()
            if args.start > end:
                raise ValueError(f"--start {args.start} is after --end {end}")
            logger.info("Backfill %s -> %s", args.start, end)
            rows = fetch_range(args.start, end, fetched_at, args.currencies)
        else:
            rows = fetch_latest(fetched_at, args.currencies)
    except (requests.RequestException, KeyError, ValueError) as exc:
        # Fail loudly: a non-zero exit shows up in Cloud Run / the scheduler.
        # There is deliberately no silent 1:1 fallback rate; consumers keep
        # using the last known dated rate until the next successful run.
        logger.error("Failed to fetch rates: %s", exc)
        sys.exit(1)

    if args.dry_run:
        write_csv(rows, "rates.csv")
        logger.info("Wrote %d rows to rates.csv", len(rows))
        return

    try:
        project, dataset = os.environ["BQ_PROJECT"], os.environ["BQ_DATASET"]
    except KeyError as exc:
        logger.error("Missing environment variable: %s", exc.args[0])
        sys.exit(2)
    table_id = f"{project}.{dataset}.{os.environ.get('BQ_TABLE', DEFAULT_TABLE)}"

    client = bigquery.Client(project=project)
    if args.create_table:
        ensure_table(client, table_id)
    upsert_rows(client, table_id, rows)


if __name__ == "__main__":
    main()
