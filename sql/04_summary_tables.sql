-- Summary tables for the dashboard. Precomputed once per month so the
-- dashboard reads small tables (fast, ~0 MB scanned per page view).
-- Run each statement separately in Athena (database: taxi).

-- =====================================================================
-- A. ONE-TIME SETUP: build all three tables from trips_clean
-- =====================================================================

-- A1. Cube: one row per day x hour x pickup zone x distance bucket
CREATE TABLE taxi.agg_cube
WITH (format = 'PARQUET',
      external_location = 's3://nihal-taxi-pipeline/curated/agg_cube/',
      partitioned_by = ARRAY['month']) AS
SELECT date(pickup_ts)  AS trip_date,
       hour(pickup_ts)  AS hr,
       pulocationid     AS pu_zone,
       CASE WHEN trip_distance < 1  THEN '0-1 mi'
            WHEN trip_distance < 3  THEN '1-3 mi'
            WHEN trip_distance < 5  THEN '3-5 mi'
            WHEN trip_distance < 10 THEN '5-10 mi'
            WHEN trip_distance < 20 THEN '10-20 mi'
            ELSE '20+ mi' END AS dist_bucket,
       count(*)                     AS trips,
       sum(total_amount)            AS revenue,
       sum(fare_amount)             AS fare_sum,
       sum(trip_distance)           AS miles_sum,
       sum(least(greatest(date_diff('second', pickup_ts, dropoff_ts), 0), 10800)) / 60.0 AS minutes_sum,
       sum(CASE WHEN fare_amount > 0 THEN tip_amount / fare_amount END) AS tip_ratio_sum,
       count_if(fare_amount > 0)    AS tip_ratio_n,
       month
FROM taxi.trips_clean
WHERE date_format(pickup_ts, '%Y-%m') = month   -- drop rows with bad dates
GROUP BY 1, 2, 3, 4, month;

-- A2. Routes: one row per pickup zone -> dropoff zone
CREATE TABLE taxi.agg_routes
WITH (format = 'PARQUET',
      external_location = 's3://nihal-taxi-pipeline/curated/agg_routes/',
      partitioned_by = ARRAY['month']) AS
SELECT pulocationid AS pu_zone,
       dolocationid AS do_zone,
       count(*)            AS trips,
       sum(total_amount)   AS revenue,
       sum(trip_distance)  AS miles_sum,
       sum(least(greatest(date_diff('second', pickup_ts, dropoff_ts), 0), 10800)) / 60.0 AS minutes_sum,
       month
FROM taxi.trips_clean
WHERE date_format(pickup_ts, '%Y-%m') = month
GROUP BY 1, 2, month;

-- A3. Trip-length distribution (minutes, capped at 60)
CREATE TABLE taxi.agg_duration
WITH (format = 'PARQUET',
      external_location = 's3://nihal-taxi-pipeline/curated/agg_duration/',
      partitioned_by = ARRAY['month']) AS
SELECT least(greatest(date_diff('minute', pickup_ts, dropoff_ts), 0), 60) AS minutes,
       count(*) AS trips,
       month
FROM taxi.trips_clean
WHERE date_format(pickup_ts, '%Y-%m') = month
GROUP BY 1, month;

-- Check:
SELECT month, sum(trips) AS trips FROM taxi.agg_cube GROUP BY 1 ORDER BY 1;


-- =====================================================================
-- B. MONTHLY REFRESH for a new month (replace 2026-11 with the month)
--    First, in S3 delete these folders if they exist (makes re-runs safe):
--      curated/agg_cube/month=2026-11/
--      curated/agg_routes/month=2026-11/
--      curated/agg_duration/month=2026-11/
--    Then run the three INSERTs below. Column order must match the tables.
-- =====================================================================

INSERT INTO taxi.agg_cube
SELECT date(pickup_ts), hour(pickup_ts), pulocationid,
       CASE WHEN trip_distance < 1 THEN '0-1 mi' WHEN trip_distance < 3 THEN '1-3 mi'
            WHEN trip_distance < 5 THEN '3-5 mi' WHEN trip_distance < 10 THEN '5-10 mi'
            WHEN trip_distance < 20 THEN '10-20 mi' ELSE '20+ mi' END,
       count(*), sum(total_amount), sum(fare_amount), sum(trip_distance),
       sum(least(greatest(date_diff('second', pickup_ts, dropoff_ts), 0), 10800)) / 60.0,
       sum(CASE WHEN fare_amount > 0 THEN tip_amount / fare_amount END),
       count_if(fare_amount > 0),
       month
FROM taxi.trips_clean
WHERE month = '2026-11' AND date_format(pickup_ts, '%Y-%m') = month
GROUP BY 1, 2, 3, 4, month;

INSERT INTO taxi.agg_routes
SELECT pulocationid, dolocationid, count(*), sum(total_amount), sum(trip_distance),
       sum(least(greatest(date_diff('second', pickup_ts, dropoff_ts), 0), 10800)) / 60.0,
       month
FROM taxi.trips_clean
WHERE month = '2026-11' AND date_format(pickup_ts, '%Y-%m') = month
GROUP BY 1, 2, month;

INSERT INTO taxi.agg_duration
SELECT least(greatest(date_diff('minute', pickup_ts, dropoff_ts), 0), 60), count(*), month
FROM taxi.trips_clean
WHERE month = '2026-11' AND date_format(pickup_ts, '%Y-%m') = month
GROUP BY 1, month;
