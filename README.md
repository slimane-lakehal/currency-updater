# currency-updater

[![CI](https://github.com/slimane-lakehal/currency-updater/actions/workflows/ci.yml/badge.svg)](https://github.com/slimane-lakehal/currency-updater/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![BigQuery](https://img.shields.io/badge/BigQuery-MERGE%20upsert-4285F4?logo=googlebigquery&logoColor=white)
![Cloud Run Jobs](https://img.shields.io/badge/Cloud%20Run-Jobs-4285F4?logo=googlecloud&logoColor=white)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-261230)](https://docs.astral.sh/ruff/)

Keep a BigQuery table of daily **EUR exchange rates** up to date: one small Python script, no API key, safe to re-run.

- **Free data source**: [Frankfurter](https://frankfurter.dev) (ECB-backed, daily, with full history). No signup or key.
- **Idempotent**: rates are written with a BigQuery `MERGE` on `(currency, rate_date)`. Re-run it as often as you like, or resume after a failure, and you get no duplicates.
- **Daily + backfill**: a cheap daily run for the latest rates, and a one-shot historical load from any start date.
- **Ready for Cloud Run Jobs**: includes a `Dockerfile`, and exits non-zero on failure so your scheduler and alerts see it.
- **Convert with a multiplication**: rates are stored as *EUR per 1 unit of currency*, so `amount_eur = amount * eur_rate`.

## Output table

| column       | type        | description                                   |
|--------------|-------------|-----------------------------------------------|
| `currency`   | `STRING`    | ISO 4217 code (`USD`, `GBP`, …)               |
| `rate_date`  | `DATE`      | Publication date of the rate                  |
| `eur_rate`   | `NUMERIC`   | EUR per 1 unit of `currency` (8 decimals)     |
| `fetched_at` | `TIMESTAMP` | When the script fetched the rate (UTC)        |

Unique key: `(currency, rate_date)`. The table is clustered by `currency`.

## Quick start

```bash
git clone <this-repo> && cd currency-updater
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Authenticate to Google Cloud (Application Default Credentials)
gcloud auth application-default login

export BQ_PROJECT=my-gcp-project
export BQ_DATASET=reference            # must already exist

python main.py --create-table          # creates the table, loads the latest rates
```

Try it without BigQuery or credentials:

```bash
python main.py --dry-run --currencies USD,GBP   # writes rates.csv
```

## Usage

```text
python main.py [--backfill --start YYYY-MM-DD [--end YYYY-MM-DD]]
               [--currencies USD,GBP,...] [--create-table] [--dry-run]
```

| flag                | effect                                                                   |
|---------------------|--------------------------------------------------------------------------|
| *(none)*            | Load the latest published rate of each currency (daily mode)             |
| `--backfill`        | Load a historical range. Requires `--start`                              |
| `--start` / `--end` | Range bounds, inclusive. `--end` defaults to today (UTC)                 |
| `--currencies`      | Comma-separated list to keep. Default: all ~200 symbols Frankfurter publishes, **including crypto and metals** |
| `--create-table`    | Create the table first if it doesn't exist                               |
| `--dry-run`         | Skip BigQuery and write `rates.csv` in the current directory             |

### Environment variables

| variable     | required          | default          | description                     |
|--------------|-------------------|------------------|---------------------------------|
| `BQ_PROJECT` | yes (not dry-run) |                  | GCP project that owns the dataset |
| `BQ_DATASET` | yes (not dry-run) |                  | Target dataset                  |
| `BQ_TABLE`   | no                | `currency_rates` | Target table name               |

The service account or user needs `roles/bigquery.dataEditor` on the dataset and `roles/bigquery.jobUser` on the project.

### Using the rates

Weekends and holidays have no published rate, so join **as of** the latest rate on or before the transaction date:

```sql
select
  o.order_id,
  round(o.amount * r.eur_rate, 2) as amount_eur
from orders o
left join `my-project.reference.currency_rates` r
  on r.currency = o.currency
 and r.rate_date <= o.order_date
qualify row_number() over (
  partition by o.order_id order by r.rate_date desc
) = 1
```

## Deploy on Cloud Run Jobs

```bash
gcloud run jobs deploy currency-updater \
  --source . --region europe-west1 \
  --set-env-vars BQ_PROJECT=my-gcp-project,BQ_DATASET=reference \
  --task-timeout 120s

# one-off historical load (give it more time than the daily run)
gcloud run jobs execute currency-updater \
  --args=--backfill,--start,2024-01-01 --task-timeout=1800s

# then run the daily job on a schedule, e.g. with Cloud Scheduler (weekdays 17:00 CET)
```

Rates are published by the ECB around 16:00 CET on business days, so schedule the daily run after that.

## Design notes

- **Why invert the rate?** Frankfurter returns "X per 1 EUR". Storing `1 / rate` makes converting to EUR a multiplication. Round the converted *amount* downstream, not the rate (the table keeps 8 decimals).
- **Why batches?** A long backfill sent as one `MERGE` exceeds BigQuery's ~10 MB request limit. Rows are merged 5,000 at a time, and each batch is independently idempotent.
- **Failure behavior**: if Frankfurter is unreachable or returns bad data, the script logs the error and exits with status `1`. There is deliberately no silent fallback rate (such as 1:1). Consumers keep using the last known dated rate through the as-of join.

## Development

```bash
pip install -r requirements-dev.txt
pytest
```

## License

[MIT](LICENSE). See also [CONTRIBUTING](CONTRIBUTING.md) and the [CHANGELOG](CHANGELOG.md).

## Data source

Rates are served by [Frankfurter](https://frankfurter.dev). Check their terms for your usage and volume, and be kind to the free service: use `--currencies` and run the daily job once a day.
