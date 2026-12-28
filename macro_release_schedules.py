"""Exact publisher times for CPI, PPI, GDP and PCE; never infer dates."""
from datetime import date, datetime, time, timedelta

import requests

from bls_payroll import NY, get_bls_schedule

BLS_URLS = {
    "Consumer Price Index": "https://www.bls.gov/schedule/news_release/cpi.htm",
    "Producer Price Index": "https://www.bls.gov/schedule/news_release/ppi.htm",
}
# Exact dates verified on each BLS release table on 2026-12-27.
BLS_SNAPSHOTS = {
    "Consumer Price Index": tuple(date(2027, m, d) for m, d in enumerate(
        (13, 11, 10, 13, 12, 10, 14, 11, 14, 14, 10, 10), 1)),
    "Producer Price Index": tuple(date(2027, m, d) for m, d in enumerate(
        (14, 12, 12, 14, 13, 11, 15, 10, 10, 15, 12, 15), 1)),
}
BEA_URL = "https://apps.bea.gov/API/signup/release_dates.json"
BEA_NAMES = ("Gross Domestic Product", "Personal Income and Outlays")
# Bounded exact January dates independently checked on each publisher on 2026-12-18.
JANUARY_DAYS = {
    "Consumer Price Index": 13,
    "Producer Price Index": 14,
    "Gross Domestic Product": 28,
    "Personal Income and Outlays": 28,
}


def parse_bea_schedule(data, name, today):
    try:
        rows = data[name]["release_dates"]
        if not isinstance(rows, list):
            return {}
        starts = {}
        for row in rows:
            start = datetime.fromisoformat(row)
            if start.utcoffset() is None:
                return {}
            start = start.astimezone(NY)
            day = start.date()
            if today <= day <= today + timedelta(days=400):
                if day in starts and starts[day] != start:
                    return {}
                starts[day] = start
        return starts
    except (TypeError, ValueError, KeyError, OverflowError):
        return {}


def publisher_schedules(session, today):
    """Map name to (time by NY date, publisher URL, source label)."""
    result = {}
    for name, url in BLS_URLS.items():
        starts, source = get_bls_schedule(session, today, name, url, BLS_SNAPSHOTS[name])
        result[name] = (starts, url, source)
    data = {}
    try:
        response = session.get(BEA_URL, timeout=15)
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError):
        pass
    for name in BEA_NAMES:
        result[name] = (parse_bea_schedule(data, name, today), BEA_URL, "live publisher schedule")
    for name, (starts, url, source) in result.items():
        if name in BEA_NAMES and not starts:
            day = date(2027, 1, JANUARY_DAYS[name])
            if today <= day <= today + timedelta(days=400):
                starts = {day: datetime.combine(day, time(8, 30), tzinfo=NY)}
                source = "verified publisher snapshot (2026-12-18)"
        result[name] = (starts, url, source)
    return result
