-- Monthly load. Run each statement separately.
-- Before step 2, delete s3://nihal-taxi-pipeline/curated/trips_clean/month=<YYYY-MM>/
-- so a re-run does not create duplicates.

-- 1. Register the new raw partition
MSCK REPAIR TABLE taxi.yellow;

-- 2. Append the new month to the clean table
INSERT INTO taxi.trips_clean
SELECT tpep_pickup_datetime, tpep_dropoff_datetime,
       passenger_count, trip_distance,
       pulocationid, dolocationid,
       fare_amount, tip_amount, total_amount, month
FROM taxi.yellow
WHERE month = '2026-10' AND trip_distance > 0 AND total_amount > 0;
