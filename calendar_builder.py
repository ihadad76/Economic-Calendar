"""Create a conservative calendar from FRED's published release dates.

FRED provides release DATES, not intraday release times. Times below are
documented regular publication times and should be checked against source notices.
"""
import os
import logging
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from icalendar import Calendar, Event, Alarm
from bls_payroll import BLS_PAYROLL_URL, VERIFIED_RELEASES, get_payroll_schedule, report_schedule_warning
from macro_release_schedules import BLS_SNAPSHOTS, publisher_schedules
from official_schedules import add_official_schedules
from fed_speeches import add_chair_speeches
from event_descriptions import event_description
from spglobal_pmi import add_spglobal_pmi
from jobless_claims import add_jobless_claims
from market_holidays import add_market_holidays
from confirmed_earnings import add_confirmed_earnings

API = "https://api.stlouisfed.org/fred"
NY = ZoneInfo("America/New_York")
OUTPUT = Path("docs/calendar.ics")
# These are release names, not individual data series: headline and core share a release.
RELEASES = {
    "Consumer Price Index": ("CPI (headline + core)", time(8, 30)),
    "Producer Price Index": ("PPI (headline + core)", time(8, 30)),
    "Employment Situation": ("NFP + Unemployment", time(8, 30)),
    "Personal Income and Outlays": ("PCE + Core PCE", time(8, 30)),
    "Gross Domestic Product": ("GDP", time(8, 30)),
}

def request_json(session, path, key, **params):
    response = session.get(
        API + path,
        params={"api_key": key, "file_type": "json", **params},
        timeout=35,
    )
    response.raise_for_status()
    return response.json()

def main():
    key = os.environ.get("FRED_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Missing FRED_API_KEY GitHub Actions secret")
    session = requests.Session()
    session.headers["User-Agent"] = "PersonalEconomicCalendar/1.0"
    releases = request_json(session, "/releases", key, limit=1000)["releases"]
    matches = {}
    for release in releases:
        name = release["name"].strip()
        if name in RELEASES:
            matches[name] = int(release["id"])
    missing = set(RELEASES) - set(matches)
    if missing:
        raise RuntimeError(f"FRED release names not found: {sorted(missing)}")
    now = datetime.now(timezone.utc)
    today = now.astimezone(NY).date()
    calendar = Calendar()
    calendar.add("prodid", "-//Personal US Macro Calendar//EN")
    calendar.add("version", "2.0")
    calendar.add("calscale", "GREGORIAN")
    calendar.add("x-wr-calname", "US Macro Events")
    total = 0
    published = publisher_schedules(session, today)
    for name, release_id in matches.items():
        label, clock = RELEASES[name]
        data = request_json(
            session, "/release/dates", key, release_id=release_id,
            include_release_dates_with_no_data="true",
            sort_order="desc", limit=1000,
        )
        future = sorted({
            date.fromisoformat(item["date"])
            for item in data["release_dates"]
            if today - timedelta(days=7) <= date.fromisoformat(item["date"])
            <= today + timedelta(days=400)
        })
        logging.info("%s: %d upcoming/recent dates", name, len(future))
        starts, source_url, source = published.get(name, ({}, "", ""))
        if name == "Employment Situation":
            starts, source = get_payroll_schedule(session, today)
            source_url = BLS_PAYROLL_URL
        if starts:
            if name in ("Consumer Price Index", "Producer Price Index", "Employment Situation"):
                # The BLS table defines releases. Prevent a conflicting FRED
                # date in a publisher-covered month from emitting a second alert.
                coverage = {(day.year, day.month) for day in starts}
                historical_snapshot = VERIFIED_RELEASES if name == "Employment Situation" else BLS_SNAPSHOTS[name]
                clashes = [day for day in future if day >= today and day not in starts
                           and ((day.year, day.month) in coverage or day in historical_snapshot)]
                if clashes:
                    report_schedule_warning(f"{name}: ignoring conflicting FRED dates {clashes}; publisher schedule used.")
                    future = [day for day in future if day not in clashes]
            missing_publisher_days = starts.keys() - set(future)
            future = sorted(set(future) | starts.keys())
            if missing_publisher_days:
                notice = f"{name}: added {len(missing_publisher_days)} missing FRED date(s) from {source}."
                logging.warning(notice)
                if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
                    with open(summary, "a", encoding="utf-8") as out:
                        out.write(f"\n- {notice}\n")
        if not future:
            raise RuntimeError(f"No upcoming/recent dates for {name}; preserving previous feed")
        for day in future:
            start = starts.get(day) or datetime.combine(day, clock, tzinfo=NY)
            event = Event()
            event.add("uid", f"fred-{release_id}-{day.isoformat()}@economic-calendar")
            event.add("summary", label)
            event.add("dtstart", start)
            event.add("dtend", start + timedelta(minutes=15))
            event.add("dtstamp", now)
            if day in starts:
                event.add("description", event_description(name, source_url,
                    "התאריך ושעת הפרסום מבוססים על לוח הפרסומים הרשמי."))
                event.add("url", source_url)
            else:
                event.add("description", event_description(name,
                    f"https://fred.stlouisfed.org/releases?rid={release_id}",
                    "התאריך מבוסס על FRED; שעת הפרסום היא השעה המקובלת ולא מתקבלת מ־FRED. יש לאמת שינויים חריגים מול הגוף המפרסם."))
                event.add("url", f"https://fred.stlouisfed.org/releases?rid={release_id}")
            alarm = Alarm()
            alarm.add("action", "DISPLAY")
            alarm.add("description", f"{label} in 30 minutes")
            alarm.add("trigger", timedelta(minutes=-30))
            event.add_component(alarm)
            calendar.add_component(event)
            total += 1
    total += add_official_schedules(calendar, now)
    total += add_spglobal_pmi(calendar, now)
    total += add_jobless_claims(calendar, now)
    total += add_market_holidays(calendar, now)
    total += add_confirmed_earnings(calendar, now)
    total += add_chair_speeches(calendar, now)
    if total < len(RELEASES):
        raise RuntimeError("Insufficient release dates; refusing to publish")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_bytes(calendar.to_ical())
    logging.info("Wrote %d events", total)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
