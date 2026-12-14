-- Analysis queries on taxi.trips_clean. Run one at a time.

-- Trips by pickup hour
SELECT hour(pickup_ts) AS hr, count(*) AS trips
FROM taxi.trips_clean
GROUP BY 1 ORDER BY 1;

-- Average tip % by hour (card tips only; cash tips are not recorded)
SELECT hour(pickup_ts) AS hr,
       round(avg(tip_amount / fare_amount) * 100, 1) AS tip_pct
FROM taxi.trips_clean
WHERE fare_amount > 0
GROUP BY 1 ORDER BY 1;

-- Average trip minutes and miles per month
SELECT month,
       round(avg(date_diff('minute', pickup_ts, dropoff_ts)), 1) AS avg_minutes,
       round(avg(trip_distance), 2) AS avg_miles
FROM taxi.trips_clean
GROUP BY month ORDER BY month;

-- Top 10 pickup zones (one month)
SELECT pulocationid, count(*) AS trips
FROM taxi.trips_clean
WHERE month = '2026-10'
GROUP BY 1 ORDER BY trips DESC LIMIT 10;

-- Revenue per month, millions USD
SELECT month, round(sum(total_amount) / 1e6, 2) AS revenue_musd
FROM taxi.trips_clean
GROUP BY month ORDER BY month;
