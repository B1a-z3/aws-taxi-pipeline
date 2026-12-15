-- Build the clean, partitioned table from the raw crawler table (run once).
CREATE TABLE taxi.trips_clean
WITH (format = 'PARQUET',
      external_location = 's3://nihal-taxi-pipeline/curated/trips_clean/',
      partitioned_by = ARRAY['month']) AS
SELECT tpep_pickup_datetime  AS pickup_ts,
       tpep_dropoff_datetime AS dropoff_ts,
       passenger_count, trip_distance,
       pulocationid, dolocationid,
       fare_amount, tip_amount, total_amount,
       month
FROM taxi.yellow
WHERE trip_distance > 0 AND total_amount > 0;
