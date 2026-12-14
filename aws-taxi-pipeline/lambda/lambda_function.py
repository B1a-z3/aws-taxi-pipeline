"""Ingest one month of NYC TLC yellow taxi data into S3.

Event: {"month": "YYYY-MM"} for a backfill, or {} to fetch the month
from ~2 months ago (TLC publishes with a lag).
Env:   BUCKET = target S3 bucket
"""
import datetime
import os
import urllib.request

import boto3

s3 = boto3.client("s3")
BASE = "https://d37ci6vzurychx.cloudfront.net/trip-data"


def lambda_handler(event, context):
    month = (event or {}).get("month")
    if not month:
        d = datetime.date.today().replace(day=1) - datetime.timedelta(days=60)
        month = d.strftime("%Y-%m")

    name = f"yellow_tripdata_{month}.parquet"
    key = f"raw/yellow/month={month}/{name}"

    with urllib.request.urlopen(f"{BASE}/{name}") as r:
        s3.upload_fileobj(r, os.environ["BUCKET"], key)

    return {"saved": key}
