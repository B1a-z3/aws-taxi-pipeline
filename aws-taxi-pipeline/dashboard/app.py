"""NYC taxi dashboard. Reads taxi.trips_clean through Athena.

Run:  streamlit run dashboard/app.py
Needs AWS credentials on this machine (aws configure) with Athena + S3 read access.
"""
import pandas as pd
import streamlit as st
from pyathena import connect

REGION = "us-east-2"
STAGING = "s3://nihal-taxi-pipeline/athena-results/dashboard/"

st.set_page_config(page_title="NYC Taxi Dashboard", layout="wide")


def aws_keys() -> dict:
    """Use keys from Streamlit secrets when deployed; fall back to `aws configure` locally."""
    try:
        sec = st.secrets.get("aws", st.secrets)
        if "AWS_ACCESS_KEY_ID" in sec:
            return {
                "aws_access_key_id": sec["AWS_ACCESS_KEY_ID"],
                "aws_secret_access_key": sec["AWS_SECRET_ACCESS_KEY"],
            }
    except Exception:
        pass
    return {}


@st.cache_resource
def conn():
    return connect(s3_staging_dir=STAGING, region_name=REGION, schema_name="taxi", **aws_keys())


@st.cache_data(ttl=3600)  # cache 1 hour so page reloads don't re-run (and re-bill) queries
def q(sql: str) -> pd.DataFrame:
    return pd.read_sql(sql, conn())


months = q("SELECT DISTINCT month FROM trips_clean ORDER BY month")["month"].tolist()

st.title("NYC Yellow Taxi Dashboard")
st.caption("Data: NYC TLC trip records · Pipeline: Lambda → S3 → Glue → Athena")
month = st.sidebar.selectbox("Month", months, index=len(months) - 1)
where = f"WHERE month = '{month}'"

# KPI row
k = q(f"""
SELECT count(*) AS trips,
       round(sum(total_amount) / 1e6, 2) AS revenue_m,
       round(avg(trip_distance), 2) AS avg_miles,
       round(avg(date_diff('minute', pickup_ts, dropoff_ts)), 1) AS avg_min
FROM trips_clean {where}
""").iloc[0]
c1, c2, c3, c4 = st.columns(4)
c1.metric("Trips", f"{int(k.trips):,}")
c2.metric("Revenue", f"${k.revenue_m}M")
c3.metric("Avg distance", f"{k.avg_miles} mi")
c4.metric("Avg trip time", f"{k.avg_min} min")

left, right = st.columns(2)
with left:
    st.subheader("Trips by pickup hour")
    df = q(f"SELECT hour(pickup_ts) AS hr, count(*) AS trips FROM trips_clean {where} GROUP BY 1 ORDER BY 1")
    st.bar_chart(df, x="hr", y="trips")
with right:
    st.subheader("Average tip % by hour")
    df = q(f"""
    SELECT hour(pickup_ts) AS hr, round(avg(tip_amount / fare_amount) * 100, 1) AS tip_pct
    FROM trips_clean {where} AND fare_amount > 0 GROUP BY 1 ORDER BY 1""")
    st.line_chart(df, x="hr", y="tip_pct")

left, right = st.columns(2)
with left:
    st.subheader("Top 10 pickup zones")
    df = q(f"""
    SELECT CAST(pulocationid AS varchar) AS zone, count(*) AS trips
    FROM trips_clean {where} GROUP BY 1 ORDER BY trips DESC LIMIT 10""")
    st.bar_chart(df, x="zone", y="trips", horizontal=True)
with right:
    st.subheader("Revenue per month (all months)")
    df = q("SELECT month, round(sum(total_amount) / 1e6, 2) AS revenue_m FROM trips_clean GROUP BY 1 ORDER BY 1")
    st.bar_chart(df, x="month", y="revenue_m")
