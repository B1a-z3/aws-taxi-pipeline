# NYC Taxi Data Pipeline on AWS

A serverless batch pipeline that ingests NYC yellow taxi trip data every month, catalogs it, cleans it with SQL, and serves it to a dashboard. It costs well under $1/month.

## Architecture

```mermaid
flowchart LR
    TLC[NYC TLC public site<br/>monthly Parquet] -->|HTTPS| L[Lambda<br/>taxi-data-ingestion]
    S[EventBridge Scheduler<br/>5th of each month] --> L
    L --> R[(S3 raw/)]
    R --> C[Glue Crawler]
    C --> G[Glue Data Catalog<br/>taxi.yellow]
    G --> A[Athena SQL]
    A -->|CTAS / INSERT| CU[(S3 curated/<br/>taxi.trips_clean)]
    CU --> D[Streamlit dashboard]
```

| Layer | Service | What it does |
| --- | --- | --- |
| Ingest | AWS Lambda (Python 3.12) | Downloads one month of trip data (~50 MB Parquet) into S3 |
| Schedule | EventBridge Scheduler | Triggers the Lambda monthly (`cron(0 6 5 * ? *)`) |
| Storage | Amazon S3 | `raw/` (source files), `curated/` (clean Parquet, partitioned by month) |
| Catalog | AWS Glue Crawler + Data Catalog | Infers schema and partitions so files can be queried as tables |
| Transform & query | Amazon Athena | SQL cleaning (CTAS) and analysis, billed per data scanned |
| Visualize | Streamlit | Dashboard that queries Athena |

## Results (sample)

| Month | Clean trips |
| --- | --- |
| 2025-01 | 3,325,525 |
| 2025-02 | 3,426,277 |
| 2026-10 | 4,197,414 |

<!-- Add a dashboard screenshot here: ![Dashboard](docs/dashboard.png) -->

## Repo layout

```
lambda/      Ingest function + least-privilege IAM policy
sql/         Table creation, monthly load, analysis queries
dashboard/   Streamlit app + read-only IAM policy
docs/        Screenshots
```

## Design choices

- **Serverless only.** Nothing runs between loads, so idle cost is ~$0.
- **Parquet + month partitions.** Queries filter on `month` and scan MB, not GB.
- **Athena SQL instead of Glue Spark jobs.** Cheaper and simpler at this data size.
- **Least-privilege IAM.** The Lambda can only write to `raw/*`; the dashboard can only read.
- **Lifecycle rule.** Athena query results expire after 7 days.

## Lessons learned

- `INSERT INTO` is not idempotent: re-running it duplicated a month (12.6M rows instead of 4.2M). Fixed by clearing the month's partition before loading. Next step is automating that in Step Functions.
- `MSCK REPAIR TABLE` is needed before new partitions are visible to Athena.

## Run the dashboard locally

1. Create an IAM user for the dashboard with `dashboard/dashboard-iam-policy.json`, create an access key, and run `aws configure` (region `us-east-2`).
2. Install and run:
   ```bash
   pip install -r dashboard/requirements.txt
   streamlit run dashboard/app.py
   ```

## Roadmap

- [ ] Step Functions: Lambda → MSCK REPAIR → clear partition → INSERT, fully automated
- [ ] Join TLC zone lookup for zone names
- [ ] Infrastructure as code (Terraform or AWS CDK)
