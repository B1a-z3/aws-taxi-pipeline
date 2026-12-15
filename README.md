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
    CU -->|summary tables| AG[(S3 curated/agg_*)]
    AG --> D[Streamlit dashboard]
```

| Layer | Service | What it does |
| --- | --- | --- |
| Ingest | AWS Lambda (Python 3.12) | Downloads one month of trip data (~50 MB Parquet) into S3 |
| Schedule | EventBridge Scheduler | Triggers the Lambda monthly (`cron(0 6 5 * ? *)`) |
| Storage | Amazon S3 | `raw/` (source files), `curated/` (clean Parquet, partitioned by month) |
| Catalog | AWS Glue Crawler + Data Catalog | Infers schema and partitions so files can be queried as tables |
| Transform & query | Amazon Athena | SQL cleaning (CTAS) and analysis, billed per data scanned |
| Serve | Athena summary tables | `agg_cube`, `agg_routes`, `agg_duration`: precomputed monthly so page views scan ~0 MB |
| Visualize | Streamlit + Plotly | Interactive dashboard with maps, filters, forecast and pipeline health |

## Results (sample)

| Month | Clean trips |
| --- | --- |
| 2025-01 | 3,325,525 |
| 2025-02 | 3,426,277 |
| 2025-03 | 3,977,523 |
| 2026-03 | 3,811,602 |
| 2026-10 | 4,197,414 |

**March 2025 → March 2026:** trips −4.2%, average fare +11% ($27.17 → $30.22), average distance −9%. Fewer, shorter, pricier rides.

### Athena queries

| | |
| --- | --- |
| ![Rows per month](docs/Athena%20rows%20per%20month.png) | ![March 2025 vs 2026](docs/mar%202025%20vs%202026.png) |
| ![Busiest hours](docs/Busiest-hr.png) | ![Top routes](docs/top-routes.png) |

![Partition pruning](docs/Partition-pruning.png)

## Dashboard

![Dashboard](docs/Dashboard.png)

- **Map & routes:** NYC taxi-zone choropleth (trips, fare, tip %, trip time) and the busiest pickup → drop-off routes
- **Filters:** borough, weekday/weekend, hour range and distance; every chart and KPI updates together
- **Month-over-month KPIs:** trips, revenue, fare, trip time, distance, tip %
- **Zone explorer:** click a zone on the map to see its hourly pattern vs the city and its top destinations
- **Airports:** JFK, LaGuardia and Newark pickups, drop-offs, fares and where riders come from
- **Money & weather:** tips by hour, distance vs fare, and daily trips joined with Open-Meteo rainfall
- **Forecast & anomalies:** flags unusual days vs the same weekday and projects next week with a seasonal baseline
- **Compare months:** any two months side by side on per-day numbers (fair for 28- vs 31-day months), by hour, weekday and zone
- **Pipeline health:** which months landed in S3, made it to the clean and summary tables, and when the next run is

| | |
| --- | --- |
| ![Compare months](docs/Compare%20months.png) | ![Demand heatmap](docs/Demand%20heatmap.png) |
| ![Forecast](docs/Forecast.png) | ![Pipeline health](docs/Pipeline%20health.png) |

## Repo layout

```
lambda/      Ingest function + least-privilege IAM policy
sql/         Table creation, monthly load, analysis queries
dashboard/   Streamlit app, taxi-zone GeoJSON, read-only IAM policy
docs/        Screenshots
```

## Design choices

- **Serverless only.** Nothing runs between loads, so idle cost is ~$0.
- **Parquet + month partitions.** Queries filter on `month` and scan MB, not GB.
- **Athena SQL instead of Glue Spark jobs.** Cheaper and simpler at this data size.
- **Least-privilege IAM.** The Lambda can only write to `raw/*`; the dashboard can only read.
- **Lifecycle rule.** Athena query results expire after 7 days.
- **Precomputed summary tables.** The dashboard loads one small cube per month and filters it in pandas, instead of running a query per chart.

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
- [ ] Infrastructure as code (Terraform or AWS CDK)

## Credits

Trip data and taxi-zone boundaries: [NYC Taxi & Limousine Commission](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page). Weather: [Open-Meteo](https://open-meteo.com/).
