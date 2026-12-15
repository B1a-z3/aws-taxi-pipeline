"""NYC Taxi Analytics: an advanced Streamlit dashboard on top of an AWS data pipeline.

Reads small precomputed summary tables (taxi.agg_cube, agg_routes, agg_duration)
through Amazon Athena, then filters and aggregates in pandas.

Run locally:  streamlit run dashboard/app.py
Credentials:  Streamlit secrets (deployed) or `aws configure` (local).
"""
import datetime as dt
import json
from pathlib import Path

import boto3
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import streamlit as st
from pyathena import connect
from pyathena.pandas.cursor import PandasCursor

# ---------------------------------------------------------------- settings
REGION = "us-east-2"
BUCKET = "nihal-taxi-pipeline"
STAGING = f"s3://{BUCKET}/athena-results/dashboard/"
GEOJSON = Path(__file__).parent / "assets" / "taxi_zones.geojson"
ACCENT, RED, GREEN = "#F7B500", "#FF5A5F", "#3DDC97"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
BUCKETS = ["0-1 mi", "1-3 mi", "3-5 mi", "5-10 mi", "10-20 mi", "20+ mi"]
AIRPORTS = {132: "JFK", 138: "LaGuardia", 1: "Newark (EWR)"}
NYC_LAT, NYC_LON = 40.7128, -74.0060

st.set_page_config(page_title="NYC Taxi Analytics", page_icon="🚕", layout="wide")
px.defaults.template = "plotly_dark"
st.markdown(
    """
    <style>
      .block-container {padding-top: 1.6rem;}
      [data-testid="stMetric"] {
        background: rgba(247,181,0,0.06); border: 1px solid rgba(247,181,0,0.25);
        border-radius: 12px; padding: 12px 16px;
      }
      [data-testid="stMetricValue"] {font-size: 1.6rem;}
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------- AWS access
def aws_keys() -> dict:
    """Keys from Streamlit secrets when deployed; empty (use `aws configure`) locally."""
    try:
        sec = st.secrets.get("aws", st.secrets)  # top-level or an [aws] section
        if "AWS_ACCESS_KEY_ID" in sec:
            return {"aws_access_key_id": sec["AWS_ACCESS_KEY_ID"],
                    "aws_secret_access_key": sec["AWS_SECRET_ACCESS_KEY"]}
    except Exception:
        pass
    return {}


@st.cache_resource
def conn():
    # PandasCursor reads results straight from S3: much faster for 100k+ rows
    return connect(s3_staging_dir=STAGING, region_name=REGION, schema_name="taxi",
                   cursor_class=PandasCursor, **aws_keys())


@st.cache_data(ttl=3600, show_spinner="Querying Athena…")
def q(sql: str) -> pd.DataFrame:
    return conn().cursor().execute(sql).as_pandas()


@st.cache_data(ttl=3600)
def months_available() -> list[str]:
    return sorted(q("SELECT DISTINCT month FROM agg_cube")["month"].astype(str).tolist())


@st.cache_data(ttl=3600, show_spinner="Loading month…")
def load_month(month: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    cube = q(f"SELECT * FROM agg_cube WHERE month = '{month}'")
    routes = q(f"SELECT * FROM agg_routes WHERE month = '{month}'")
    dur = q(f"SELECT minutes, trips FROM agg_duration WHERE month = '{month}' ORDER BY minutes")
    cube["trip_date"] = pd.to_datetime(cube["trip_date"])
    return cube, routes, dur


# ---------------------------------------------------------------- reference data
@st.cache_data
def geo() -> tuple[dict, pd.DataFrame]:
    gj = json.loads(GEOJSON.read_text())
    rows = []
    for f in gj["features"]:
        c = f["geometry"]["coordinates"]
        ring = c[0] if f["geometry"]["type"] == "Polygon" else max((p[0] for p in c), key=len)
        lon, lat = np.mean([pt[0] for pt in ring]), np.mean([pt[1] for pt in ring])
        rows.append({**f["properties"], "lon": lon, "lat": lat})
    return gj, pd.DataFrame(rows)


@st.cache_data(ttl=86400, show_spinner="Fetching weather…")
def weather(start: str, end: str) -> pd.DataFrame:
    """Daily NYC weather from Open-Meteo's free archive API (no key needed)."""
    try:
        r = requests.get(
            "https://archive-api.open-meteo.com/v1/archive",
            params={"latitude": NYC_LAT, "longitude": NYC_LON, "start_date": start,
                    "end_date": end, "timezone": "America/New_York",
                    "daily": "precipitation_sum,temperature_2m_mean,snowfall_sum"},
            timeout=15)
        r.raise_for_status()
        d = pd.DataFrame(r.json()["daily"]).rename(columns={
            "time": "trip_date", "precipitation_sum": "rain_mm",
            "temperature_2m_mean": "temp_c", "snowfall_sum": "snow_cm"})
        d["trip_date"] = pd.to_datetime(d["trip_date"])
        return d.dropna(subset=["rain_mm"])
    except Exception:
        return pd.DataFrame()


@st.cache_data(ttl=600)
def raw_files() -> pd.DataFrame:
    """Raw monthly files that the Lambda landed in S3."""
    s3 = boto3.client("s3", region_name=REGION, **aws_keys())
    rows = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix="raw/yellow/"):
        for o in page.get("Contents", []):
            if o["Key"].endswith(".parquet") and "month=" in o["Key"]:
                rows.append({"month": o["Key"].split("month=")[1].split("/")[0],
                             "raw_mb": o["Size"] / 1e6, "landed": o["LastModified"]})
    return pd.DataFrame(rows, columns=["month", "raw_mb", "landed"])


# ---------------------------------------------------------------- helpers
SUMS = ["trips", "revenue", "fare_sum", "miles_sum", "minutes_sum", "tip_ratio_sum", "tip_ratio_n"]


def agg(df: pd.DataFrame, by=None) -> pd.DataFrame:
    """Sum the additive columns, then derive averages."""
    cols = [c for c in SUMS if c in df.columns]
    out = df.groupby(by, as_index=False)[cols].sum() if by else df[cols].sum().to_frame().T
    t = out["trips"].replace(0, np.nan)
    out["avg_fare"] = out["revenue"] / t
    out["avg_min"] = out["minutes_sum"] / t
    out["avg_miles"] = out["miles_sum"] / t
    out["tip_pct"] = out["tip_ratio_sum"] / out["tip_ratio_n"].replace(0, np.nan) * 100
    return out


def pct(cur, prev):
    return None if prev is None or pd.isna(prev) or prev == 0 else f"{(cur - prev) / prev:+.1%}"


def style(fig, h=340, title=None):
    fig.update_layout(height=h, margin=dict(t=40 if title else 10, b=10, l=10, r=10),
                      title=title, legend=dict(orientation="h", y=-0.15))
    return fig


def chart(fig, **kw):
    return st.plotly_chart(fig, width="stretch", **kw)


# ---------------------------------------------------------------- load
gj, zones = geo()
zone_name = dict(zip(zones.zone_id, zones.zone))
zone_boro = dict(zip(zones.zone_id, zones.borough))

try:
    months = months_available()
except Exception as e:
    st.error("Couldn't read the summary tables. Run part A of `sql/04_summary_tables.sql` in Athena first.")
    st.exception(e)
    st.stop()

# ---------------------------------------------------------------- sidebar filters
with st.sidebar:
    st.markdown("## 🚕 NYC Taxi Analytics")
    month = st.selectbox("Month", months, index=len(months) - 1)
    st.markdown("### Filters")
    boros = st.multiselect("Pickup borough", sorted(zones.borough.unique()), placeholder="All boroughs")
    day_type = st.segmented_control("Days", ["All", "Weekdays", "Weekends"], default="All") or "All"
    hours = st.slider("Pickup hour", 0, 23, (0, 23))
    dists = st.multiselect("Trip distance", BUCKETS, placeholder="All distances")
    st.divider()
    st.caption("Pipeline: EventBridge → Lambda → S3 → Glue → Athena → Streamlit · cost under $1/month")
    st.markdown("[Source code on GitHub](https://github.com/B1a-z3/aws-taxi-pipeline)")


def apply_filters(cube: pd.DataFrame) -> pd.DataFrame:
    d = cube
    if boros:
        d = d[d.pu_zone.map(zone_boro).isin(boros)]
    if day_type == "Weekdays":
        d = d[d.trip_date.dt.day_of_week < 5]
    elif day_type == "Weekends":
        d = d[d.trip_date.dt.day_of_week >= 5]
    d = d[d.hr.between(*hours)]
    if dists:
        d = d[d.dist_bucket.isin(dists)]
    return d


cube_all, routes_all, dur = load_month(month)
cube = apply_filters(cube_all)
routes = routes_all[routes_all.pu_zone.map(zone_boro).isin(boros)] if boros else routes_all
idx = months.index(month)
prev_month = months[idx - 1] if idx > 0 else None
prev_cube = apply_filters(load_month(prev_month)[0]) if prev_month else None

if cube.empty:
    st.warning("No trips match these filters. Try widening them.")
    st.stop()

# ---------------------------------------------------------------- header + KPIs
st.title("NYC Yellow Taxi Analytics")
active = [name for name, on in [("borough", boros), ("days", day_type != "All"),
                                ("hours", hours != (0, 23)), ("distance", dists)] if on]
st.caption(f"**{month}**" + (f" vs **{prev_month}** (previous loaded month)" if prev_month else "")
           + (f" · filtered by {', '.join(active)}" if active else " · all trips"))

k = agg(cube).iloc[0]
p = agg(prev_cube).iloc[0] if prev_cube is not None and not prev_cube.empty else None
pv = (lambda col: None) if p is None else (lambda col: p[col])
c = st.columns(6)
c[0].metric("Trips", f"{int(k.trips):,}", pct(k.trips, pv("trips")))
c[1].metric("Revenue", f"${k.revenue / 1e6:,.1f}M", pct(k.revenue, pv("revenue")))
c[2].metric("Avg fare", f"${k.avg_fare:,.2f}", pct(k.avg_fare, pv("avg_fare")))
c[3].metric("Avg trip", f"{k.avg_min:,.1f} min", pct(k.avg_min, pv("avg_min")), delta_color="inverse")
c[4].metric("Avg distance", f"{k.avg_miles:,.2f} mi", pct(k.avg_miles, pv("avg_miles")))
c[5].metric("Avg tip", f"{k.tip_pct:,.1f}%", None if p is None else f"{k.tip_pct - p.tip_pct:+.1f} pts")

tabs = st.tabs(["🗺️ Map & routes", "⏰ Time", "📍 Zone explorer", "✈️ Airports",
                "💵 Money & weather", "🔮 Forecast & anomalies", "⚖️ Compare months", "🩺 Pipeline health"])

# ================================================================ 1. MAP & ROUTES
with tabs[0]:
    by_zone = agg(cube, "pu_zone").merge(zones, left_on="pu_zone", right_on="zone_id")
    metric = st.segmented_control(
        "Color zones by", ["Trips", "Avg fare", "Avg tip %", "Avg trip minutes"], default="Trips") or "Trips"
    col = {"Trips": "trips", "Avg fare": "avg_fare", "Avg tip %": "tip_pct", "Avg trip minutes": "avg_min"}[metric]
    by_zone["color"] = np.log10(by_zone[col].clip(lower=1)) if col == "trips" else by_zone[col]
    fig = px.choropleth_map(
        by_zone, geojson=gj, locations="pu_zone", featureidkey="properties.zone_id",
        color="color", range_color=(by_zone["color"].quantile(0.03), by_zone["color"].quantile(0.97)),
        color_continuous_scale="YlOrBr", map_style="carto-darkmatter",
        center={"lat": 40.73, "lon": -73.94}, zoom=9.6, opacity=0.75, hover_name="zone",
        hover_data={"borough": True, "trips": ":,", "avg_fare": ":$.2f", "tip_pct": ":.1f",
                    "avg_min": ":.1f", "color": False, "pu_zone": False})
    fig.update_coloraxes(colorbar_title="log₁₀ trips" if col == "trips" else metric)
    st.caption("Tip: click a zone, then open the **Zone explorer** tab.")
    event = chart(style(fig, 560), on_select="rerun", selection_mode="points", key="zone_map")
    try:
        pts = event.selection.points if event else []
        if pts and pts[0].get("location") is not None:
            st.session_state["zone_pick"] = int(pts[0]["location"])
    except Exception:
        pass

    st.subheader("Busiest routes")
    n = st.slider("Routes to show", 10, 60, 25, step=5)
    r = routes[(routes.pu_zone != routes.do_zone) & routes.pu_zone.isin(zone_name)
               & routes.do_zone.isin(zone_name)].nlargest(n, "trips")
    cen = zones.set_index("zone_id")
    fig = go.Figure()
    widths = 1 + 7 * (r.trips - r.trips.min()) / max(r.trips.max() - r.trips.min(), 1)
    for (_, row), width in zip(r.iterrows(), widths):
        a, b = cen.loc[row.pu_zone], cen.loc[row.do_zone]
        fig.add_trace(go.Scattermap(
            lon=[a.lon, b.lon], lat=[a.lat, b.lat], mode="lines",
            line=dict(width=float(width), color=ACCENT), opacity=0.7, showlegend=False,
            hoverinfo="text", text=f"{a.zone} → {b.zone}<br>{int(row.trips):,} trips"))
    ends = cen.loc[sorted(set(r.pu_zone) | set(r.do_zone))]
    fig.add_trace(go.Scattermap(lon=ends.lon, lat=ends.lat, mode="markers", text=ends.zone,
                                marker=dict(size=6, color="white"), hoverinfo="text", showlegend=False))
    fig.update_layout(map=dict(style="carto-darkmatter", center=dict(lat=40.73, lon=-73.92), zoom=9.6))
    left, right = st.columns([3, 2])
    with left:
        chart(style(fig, 520))
    with right:
        tbl = r.assign(route=r.pu_zone.map(zone_name) + " → " + r.do_zone.map(zone_name),
                       avg_fare=r.revenue / r.trips, avg_min=r.minutes_sum / r.trips)
        st.dataframe(tbl[["route", "trips", "avg_fare", "avg_min"]], hide_index=True, height=520,
                     width="stretch",
                     column_config={"trips": st.column_config.ProgressColumn(
                         "Trips", format="%d", min_value=0, max_value=int(tbl.trips.max())),
                         "avg_fare": st.column_config.NumberColumn("Avg fare", format="$%.2f"),
                         "avg_min": st.column_config.NumberColumn("Avg min", format="%.0f")})
    st.caption("Routes follow the borough filter (by pickup). Hour, day and distance filters apply to the other tabs.")

# ================================================================ 2. TIME
with tabs[1]:
    hw = cube.assign(dow=cube.trip_date.dt.day_of_week).groupby(["dow", "hr"]).trips.sum()
    grid = hw.unstack(fill_value=0).reindex(index=range(7), columns=range(24), fill_value=0)
    peak = hw.idxmax()
    st.subheader("Demand heatmap: day × hour")
    st.caption(f"Busiest slot: **{DAYS[peak[0]]} {peak[1]:02d}:00** · {int(hw.max()):,} trips across the month")
    fig = go.Figure(go.Heatmap(z=grid.values, x=[f"{h:02d}" for h in range(24)], y=DAYS,
                               colorscale="YlOrBr",
                               hovertemplate="%{y} %{x}:00<br>%{z:,} trips<extra></extra>"))
    fig.update_yaxes(autorange="reversed")
    chart(style(fig, 330))

    left, right = st.columns(2)
    with left:
        daily = agg(cube, "trip_date")
        fig = px.line(daily, x="trip_date", y="trips", markers=True, color_discrete_sequence=[ACCENT],
                      labels={"trip_date": "", "trips": "Trips"})
        chart(style(fig, 320, "Trips per day"))
    with right:
        fig = px.area(dur, x="minutes", y="trips", color_discrete_sequence=[ACCENT],
                      labels={"minutes": "Trip length (min, capped at 60)", "trips": "Trips"})
        chart(style(fig, 320, "How long trips last (whole month)"))

# ================================================================ 3. ZONE EXPLORER
with tabs[2]:
    ranked = agg(cube, "pu_zone").sort_values("trips", ascending=False)
    options = [z for z in ranked.pu_zone.tolist() if z in zone_name]
    if st.session_state.get("zone_pick") not in options:
        st.session_state["zone_pick"] = options[0]
    zid = st.selectbox("Zone", options, key="zone_pick",
                       format_func=lambda z: f"{zone_name[z]} ({zone_boro[z]})")
    zc = cube[cube.pu_zone == zid]
    zk = agg(zc).iloc[0]
    m = st.columns(5)
    m[0].metric("Pickups", f"{int(zk.trips):,}", f"#{options.index(zid) + 1} of {len(options)} zones",
                delta_color="off")
    m[1].metric("Share of all pickups", f"{zk.trips / k.trips:.1%}")
    m[2].metric("Avg fare", f"${zk.avg_fare:,.2f}", pct(zk.avg_fare, k.avg_fare))
    m[3].metric("Avg trip", f"{zk.avg_min:,.1f} min", pct(zk.avg_min, k.avg_min), delta_color="inverse")
    m[4].metric("Avg tip", f"{zk.tip_pct:,.1f}%", f"{zk.tip_pct - k.tip_pct:+.1f} pts vs city")
    st.caption("Arrows compare this zone with the whole city under the same filters.")

    left, right = st.columns(2)
    with left:
        zh, city = agg(zc, "hr"), agg(cube, "hr")
        fig = go.Figure()
        fig.add_bar(x=zh.hr, y=zh.trips / zh.trips.sum() * 100, name=zone_name[zid], marker_color=ACCENT)
        fig.add_scatter(x=city.hr, y=city.trips / city.trips.sum() * 100, name="All NYC",
                        mode="lines", line=dict(color="white", dash="dot"))
        fig.update_yaxes(title="% of trips")
        fig.update_xaxes(title="Hour of day")
        chart(style(fig, 360, "When this zone is busy vs the city"))
    with right:
        dest = routes_all[routes_all.pu_zone == zid].nlargest(10, "trips")
        dest = dest.assign(dest=dest.do_zone.map(zone_name).fillna("Unknown")).sort_values("trips")
        fig = px.bar(dest, x="trips", y="dest", orientation="h", color_discrete_sequence=[ACCENT],
                     labels={"trips": "Trips", "dest": ""})
        chart(style(fig, 360, "Top 10 destinations from here"))

# ================================================================ 4. AIRPORTS
with tabs[3]:
    ap = cube_all[cube_all.pu_zone.isin(AIRPORTS)]
    ap_k = agg(ap, "pu_zone")
    to_ap = routes_all[routes_all.do_zone.isin(AIRPORTS)].groupby("do_zone").trips.sum()
    for colw, (aid, name) in zip(st.columns(len(AIRPORTS)), AIRPORTS.items()):
        row = ap_k[ap_k.pu_zone == aid]
        with colw:
            st.markdown(f"#### ✈️ {name}")
            if row.empty:
                st.caption("No pickups this month")
                continue
            row = row.iloc[0]
            a, b = st.columns(2)
            a.metric("Pickups", f"{int(row.trips):,}")
            b.metric("Drop-offs", f"{int(to_ap.get(aid, 0)):,}")
            a.metric("Avg fare", f"${row.avg_fare:,.0f}")
            b.metric("Avg trip", f"{row.avg_min:,.0f} min")
    left, right = st.columns(2)
    with left:
        h = agg(ap, ["pu_zone", "hr"])
        h["airport"] = h.pu_zone.map(AIRPORTS)
        fig = px.line(h, x="hr", y="trips", color="airport", markers=True,
                      labels={"hr": "Hour of day", "trips": "Pickups", "airport": ""})
        chart(style(fig, 340, "Airport pickups by hour"))
    with right:
        src = routes_all[routes_all.do_zone == 132].nlargest(10, "trips")
        src = src.assign(origin=src.pu_zone.map(zone_name).fillna("Unknown")).sort_values("trips")
        fig = px.bar(src, x="trips", y="origin", orientation="h", color_discrete_sequence=[ACCENT],
                     labels={"trips": "Trips", "origin": ""})
        chart(style(fig, 340, "Where JFK riders come from (top 10)"))
    st.caption("Airport views ignore the sidebar filters so the three airports stay comparable.")

# ================================================================ 5. MONEY & WEATHER
with tabs[4]:
    left, right = st.columns(2)
    with left:
        fig = px.line(agg(cube, "hr"), x="hr", y="tip_pct", markers=True, color_discrete_sequence=[ACCENT],
                      labels={"hr": "Hour of day", "tip_pct": "Avg tip %"})
        chart(style(fig, 330, "Tip % by hour (card tips)"))
    with right:
        d = agg(cube, "dist_bucket")
        d["dist_bucket"] = pd.Categorical(d.dist_bucket, BUCKETS, ordered=True)
        d = d.sort_values("dist_bucket")
        fig = go.Figure()
        fig.add_bar(x=d.dist_bucket.astype(str), y=d.trips, name="Trips", marker_color=ACCENT)
        fig.add_scatter(x=d.dist_bucket.astype(str), y=d.avg_fare, name="Avg fare ($)", yaxis="y2",
                        mode="lines+markers", line=dict(color="white"))
        fig.update_layout(yaxis=dict(title="Trips"),
                          yaxis2=dict(title="Avg fare ($)", overlaying="y", side="right"))
        chart(style(fig, 330, "Trip distance vs average fare"))

    st.subheader("🌧️ Does weather change how New York rides?")
    daily = agg(cube, "trip_date")
    w = weather(daily.trip_date.min().strftime("%Y-%m-%d"), daily.trip_date.max().strftime("%Y-%m-%d"))
    if w.empty:
        st.info("Weather data is unavailable right now (Open-Meteo archive). Try again later.")
    else:
        dw = daily.merge(w, on="trip_date")
        dw["weather"] = pd.cut(dw.rain_mm, [-0.1, 0.5, 5, 1000], labels=["Dry", "Light rain", "Heavy rain"])
        dw["day"] = np.where(dw.trip_date.dt.day_of_week >= 5, "Weekend", "Weekday")
        left, right = st.columns(2)
        with left:
            fig = px.scatter(dw, x="rain_mm", y="trips", color="day", size="revenue",
                             hover_data={"trip_date": "|%a %b %d", "temp_c": ":.1f", "revenue": False},
                             color_discrete_sequence=[ACCENT, "white"],
                             labels={"rain_mm": "Rain (mm)", "trips": "Trips that day", "day": ""})
            chart(style(fig, 340, "Daily trips vs rainfall"))
        with right:
            byw = dw.groupby("weather", observed=True).agg(
                days=("trips", "size"), trips=("trips", "mean"), tip_pct=("tip_pct", "mean")).reset_index()
            fig = go.Figure()
            fig.add_bar(x=byw.weather.astype(str), y=byw.trips, name="Avg trips/day", marker_color=ACCENT,
                        text=[f"{n} days" for n in byw.days], textposition="inside")
            fig.add_scatter(x=byw.weather.astype(str), y=byw.tip_pct, name="Avg tip %", yaxis="y2",
                            mode="lines+markers", line=dict(color="white"))
            fig.update_layout(yaxis=dict(title="Avg trips per day"),
                              yaxis2=dict(title="Tip %", overlaying="y", side="right"))
            chart(style(fig, 340, "Dry vs rainy days"))
        st.caption("Weather: Open-Meteo historical archive, daily totals for New York City.")

# ================================================================ 6. FORECAST & ANOMALIES
with tabs[5]:
    daily = agg(cube, "trip_date").sort_values("trip_date")
    daily["dow"] = daily.trip_date.dt.day_of_week
    daily["expected"] = daily.groupby("dow").trips.transform("median")
    daily["dev"] = daily.trips / daily.expected - 1
    thr = st.slider("Flag days that differ from a typical same weekday by more than (%)", 10, 50, 20) / 100
    anom = daily[daily.dev.abs() >= thr]

    # Seasonal baseline: each upcoming day = this month's average for that weekday
    stats = daily.groupby("dow").trips.agg(["mean", "min", "max"])
    fut = pd.DataFrame({"trip_date": pd.date_range(daily.trip_date.max() + pd.Timedelta(days=1), periods=7)})
    fut["dow"] = fut.trip_date.dt.day_of_week
    fut = fut.join(stats, on="dow")

    fig = go.Figure()
    fig.add_scatter(x=daily.trip_date, y=daily.trips, name="Actual", mode="lines+markers",
                    line=dict(color=ACCENT))
    fig.add_scatter(x=daily.trip_date, y=daily.expected, name="Typical for weekday",
                    mode="lines", line=dict(color="gray", dash="dot"))
    fig.add_scatter(x=anom.trip_date, y=anom.trips, name="Anomaly", mode="markers",
                    marker=dict(color=RED, size=14, symbol="circle-open", line=dict(width=3)))
    fig.add_scatter(x=pd.concat([fut.trip_date, fut.trip_date[::-1]]),
                    y=pd.concat([fut["max"], fut["min"][::-1]]), fill="toself",
                    fillcolor="rgba(61,220,151,0.15)", line=dict(width=0), name="Forecast range")
    fig.add_scatter(x=fut.trip_date, y=fut["mean"], name="Forecast", mode="lines+markers",
                    line=dict(color=GREEN, dash="dash"))
    fig.update_yaxes(title="Trips per day")
    chart(style(fig, 420, "Daily trips, anomalies and next-week forecast"))

    left, right = st.columns([2, 3])
    with left:
        st.markdown(f"**{len(anom)} unusual day(s)**")
        if anom.empty:
            st.caption("Nothing unusual at this threshold.")
        else:
            st.dataframe(
                anom.assign(day=anom.trip_date.dt.strftime("%a %b %d"),
                            change=(anom.dev * 100).round(0))[["day", "trips", "expected", "change"]],
                hide_index=True, width="stretch",
                column_config={"trips": st.column_config.NumberColumn("Trips", format="%d"),
                               "expected": st.column_config.NumberColumn("Typical", format="%d"),
                               "change": st.column_config.NumberColumn("vs typical", format="%+d%%")})
    with right:
        st.markdown("**How this works**")
        st.caption(
            "Anomalies compare each day with the median of the same weekday this month, so a quiet "
            "Sunday isn't flagged just for being a Sunday. Holidays and storms usually stand out. "
            "The forecast is a seasonal baseline: each upcoming day gets this month's average for its "
            "weekday, and the shaded band shows the lowest and highest seen. It's a simple, explainable "
            "benchmark that a fancier model would need to beat.")

# ================================================================ 7. COMPARE MONTHS
with tabs[6]:
    st.caption("Pick any two months. Numbers are shown **per day** so a 31-day December and a "
               "28-day February compare fairly. Sidebar filters apply to both.")
    dec = [m_ for m_ in months if m_.endswith("-12")]
    a_default = months.index(dec[-1]) if dec else len(months) - 1
    cc = st.columns(2)
    ma = cc[0].selectbox("Month A", months, index=a_default, key="cmp_a")
    mb = cc[1].selectbox("Month B", months, index=0 if months[0] != ma else min(1, len(months) - 1),
                         key="cmp_b")
    if ma == mb:
        st.info("Pick two different months.")
    else:
        sides = {}
        for m_ in (ma, mb):
            d_ = apply_filters(load_month(m_)[0])
            sides[m_] = (d_, max(d_.trip_date.nunique(), 1))
        rows = []
        for m_, (d_, nd) in sides.items():
            a_ = agg(d_).iloc[0]
            rows.append({"month": m_, "days": nd, "trips_per_day": a_.trips / nd,
                         "revenue_per_day": a_.revenue / nd, "avg_fare": a_.avg_fare,
                         "avg_min": a_.avg_min, "avg_miles": a_.avg_miles, "tip_pct": a_.tip_pct})
        A, B = rows
        m = st.columns(5)
        m[0].metric(f"Trips/day ({ma})", f"{A['trips_per_day']:,.0f}", pct(A["trips_per_day"], B["trips_per_day"]))
        m[1].metric("Revenue/day", f"${A['revenue_per_day'] / 1e6:,.2f}M", pct(A["revenue_per_day"], B["revenue_per_day"]))
        m[2].metric("Avg fare", f"${A['avg_fare']:,.2f}", pct(A["avg_fare"], B["avg_fare"]))
        m[3].metric("Avg trip", f"{A['avg_min']:,.1f} min", pct(A["avg_min"], B["avg_min"]), delta_color="inverse")
        m[4].metric("Avg tip", f"{A['tip_pct']:,.1f}%", f"{A['tip_pct'] - B['tip_pct']:+.1f} pts")
        st.caption(f"Deltas show **{ma}** compared with **{mb}**.")

        g = st.columns(2)
        daily = pd.concat([agg(d_, "trip_date").assign(month=m_, day=lambda x: x.trip_date.dt.day)
                           for m_, (d_, _) in sides.items()])
        g[0].plotly_chart(style(px.line(daily, x="day", y="trips", color="month", markers=True,
                                        color_discrete_sequence=[ACCENT, "#5AC8FA"],
                                        labels={"day": "Day of month", "trips": "Trips"}),
                                title="Trips by day of month"), width="stretch")
        hourly = pd.concat([agg(d_, "hr").assign(month=m_, per_day=lambda x, n=nd: x.trips / n)
                            for m_, (d_, nd) in sides.items()])
        g[1].plotly_chart(style(px.line(hourly, x="hr", y="per_day", color="month",
                                        color_discrete_sequence=[ACCENT, "#5AC8FA"],
                                        labels={"hr": "Pickup hour", "per_day": "Trips per day"}),
                                title="Average day, hour by hour"), width="stretch")

        wk = pd.concat([agg(d_.assign(dow=d_.trip_date.dt.day_of_week), "dow")
                        .assign(month=m_, per_day=lambda x, d__=d_: x.trips / x.dow.map(
                            d__.groupby(d__.trip_date.dt.day_of_week).trip_date.nunique()))
                        for m_, (d_, _) in sides.items()])
        wk["weekday"] = wk.dow.map(dict(enumerate(DAYS)))
        g = st.columns(2)
        g[0].plotly_chart(style(px.bar(wk, x="weekday", y="per_day", color="month", barmode="group",
                                       category_orders={"weekday": DAYS},
                                       color_discrete_sequence=[ACCENT, "#5AC8FA"],
                                       labels={"per_day": "Avg trips that weekday"}),
                                title="Typical weekday"), width="stretch")
        zz = [agg(d_, "pu_zone").assign(per_day=lambda x, n=nd: x.trips / n)[["pu_zone", "per_day"]]
              for m_, (d_, nd) in sides.items()]
        zc = zz[0].merge(zz[1], on="pu_zone", how="outer", suffixes=("_a", "_b")).fillna(0)
        zc["change"] = zc.per_day_a - zc.per_day_b
        zc["zone"] = zc.pu_zone.map({**zone_name, 264: "Unknown zone", 265: "Outside NYC"}).fillna(zc.pu_zone.astype(str))
        top = pd.concat([zc.nlargest(8, "change"), zc.nsmallest(8, "change")]).sort_values("change")
        top["color"] = np.where(top.change >= 0, GREEN, RED)
        fig = go.Figure(go.Bar(x=top.change, y=top.zone, orientation="h", marker_color=top.color))
        g[1].plotly_chart(style(fig, h=420, title=f"Biggest zone changes (trips/day, {ma} vs {mb})"),
                          width="stretch")
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                     column_config={"trips_per_day": st.column_config.NumberColumn("Trips/day", format="%,.0f"),
                                    "revenue_per_day": st.column_config.NumberColumn("Revenue/day", format="$%,.0f"),
                                    "avg_fare": st.column_config.NumberColumn("Avg fare", format="$%.2f"),
                                    "avg_min": st.column_config.NumberColumn("Avg min", format="%.1f"),
                                    "avg_miles": st.column_config.NumberColumn("Avg miles", format="%.2f"),
                                    "tip_pct": st.column_config.NumberColumn("Tip %", format="%.1f")})

# ================================================================ 8. PIPELINE HEALTH
with tabs[7]:
    try:
        raw = raw_files()
    except Exception as e:
        raw = pd.DataFrame(columns=["month", "raw_mb", "landed"])
        st.warning(f"Couldn't list raw files in S3 ({type(e).__name__}).")
    clean = q("SELECT month, count(*) AS clean_rows FROM trips_clean GROUP BY 1")
    summ = q("SELECT month, sum(trips) AS summary_trips FROM agg_cube GROUP BY 1")
    for d_ in (raw, clean, summ):
        d_["month"] = d_["month"].astype(str)
    h = raw.merge(clean, on="month", how="outer").merge(summ, on="month", how="outer").sort_values("month")
    h["status"] = np.select([h.clean_rows.isna(), h.summary_trips.isna()],
                            ["⚠️ Raw only: run the monthly load", "⚠️ Missing from summary tables"],
                            "✅ Loaded")
    h["coverage"] = h.summary_trips / h.clean_rows

    latest = pd.to_datetime(raw.landed, utc=True).max() if not raw.empty else None
    today = dt.date.today()
    nxt = today.replace(day=5) if today.day < 5 else (today.replace(day=1) + dt.timedelta(days=32)).replace(day=5)
    m = st.columns(4)
    m[0].metric("Months in raw", f"{len(raw)}")
    m[1].metric("Months fully loaded", f"{int((h.status == '✅ Loaded').sum())}")
    m[2].metric("Last file landed",
                "never" if latest is None else f"{(pd.Timestamp.now(tz='UTC') - latest).days} days ago")
    m[3].metric("Next scheduled run", nxt.strftime("%b %d, 6 AM CT"))
    st.dataframe(
        h[["month", "status", "raw_mb", "landed", "clean_rows", "summary_trips", "coverage"]],
        hide_index=True, width="stretch",
        column_config={"raw_mb": st.column_config.NumberColumn("Raw size", format="%.1f MB"),
                       "landed": st.column_config.DatetimeColumn("Landed in S3", format="MMM D, h:mm a"),
                       "clean_rows": st.column_config.NumberColumn("Clean rows", format="%d"),
                       "summary_trips": st.column_config.NumberColumn("In summary", format="%d"),
                       "coverage": st.column_config.ProgressColumn("Coverage", format="percent",
                                                                   min_value=0, max_value=1)})
    st.caption("Coverage just under 100% is expected: the summary tables drop trips whose pickup date "
               "falls outside their month (bad timestamps in the source data).")

st.caption("Built with AWS Lambda, S3, Glue, Athena and Streamlit · Trip data © NYC Taxi & Limousine "
           "Commission · Zone shapes from NYC TLC · Weather © Open-Meteo")
