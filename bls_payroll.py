"""Read explicitly scheduled Employment Situation dates and times from BLS."""
import logging
import os
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

BLS_PAYROLL_URL = "https://www.bls.gov/schedule/news_release/empsit.htm"
NY = ZoneInfo("America/New_York")
# Exact publication dates at 08:30 New York, checked 2026-12-27 on BLS.
VERIFIED_RELEASES = tuple(date(2027, month, day) for month, day in enumerate(
    (8, 5, 5, 2, 7, 4, 2, 6, 3, 8, 5, 3), 1))


def report_schedule_warning(message):
    logging.warning(message)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as out:
            out.write(f"\n- {message}\n")


def get_bls_schedule(session, today, name, url, snapshot, timeout=15):
    try:
        response = session.get(url, timeout=timeout)
        response.raise_for_status()
        live_rows = parse_bls_rows(response.text, today, name)
        live = {start.date(): start for start in live_rows.values()}
        reason = "no upcoming rows parsed" if not live else ""
    except requests.RequestException as exc:
        live = {}
        reason = f"request failed ({exc.__class__.__name__})"
    saved = {day: datetime.combine(day, time(8, 30), tzinfo=NY)
             for day in snapshot if today <= day <= today + timedelta(days=400)}
    if not live:
        report_schedule_warning(f"{name}: {reason}; verified BLS snapshot (2026-12-27), coverage through {max(saved, default='none')}.")
        return saved, "verified BLS snapshot (2026-12-27)"
    # The verified snapshot's reference month is the previous month. A live
    # release may move into another calendar month, so match references.
    def snapshot_ref(day):
        return (day.replace(day=1) - timedelta(days=1)).replace(day=1)
    missing = {day: start for day, start in saved.items()
               if snapshot_ref(day) not in live_rows and day not in live}
    if missing:
        report_schedule_warning(f"{name}: live schedule incomplete; {len(missing)} dates retained from verified BLS snapshot (2026-12-27), through {max(missing)}.")
        return {**missing, **live}, "live BLS schedule + verified snapshot (2026-12-27)"
    if max(live) < today + timedelta(days=60):
        report_schedule_warning(f"{name}: schedule coverage ends {max(live)}.")
    return live, "live BLS schedule"



def parse_bls_rows(html, today, release_name):
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find("h2", string=f"Schedule of Releases for the {release_name}")
    table = heading.find_next_sibling("table", class_="release-list") if heading else None
    if table is None or [h.get_text(strip=True) for h in table.select("thead th")] != [
        "Reference Month", "Release Date", "Release Time"
    ]:
        return {}
    starts = {}
    for row in table.select("tbody tr"):
        cells = row.find_all("td", recursive=False)
        if len(cells) != 3:
            continue
        reference_month = cells[0].get_text(" ", strip=True)
        release_date = cells[1].get_text(strip=True).replace(".", "")
        release_time = cells[2].get_text(strip=True)
        try:
            reference = datetime.strptime(reference_month, "%B %Y").date()
            start = datetime.strptime(
                f"{release_date} {release_time}", "%b %d, %Y %I:%M %p"
            ).replace(tzinfo=NY)
        except ValueError:
            continue
        if today <= start.date() <= today + timedelta(days=400):
            if reference in starts and starts[reference] != start:
                return {}
            if any(x.date() == start.date() and x != start for x in starts.values()):
                return {}
            starts[reference] = start
    return starts


def parse_bls_schedule(html, today, release_name):
    return {start.date(): start for start in parse_bls_rows(html, today, release_name).values()}


def parse_payroll_schedule(html, today):
    return parse_bls_schedule(html, today, "Employment Situation")


def get_payroll_schedule(session, today):
    return get_bls_schedule(session, today, "Employment Situation", BLS_PAYROLL_URL,
                            VERIFIED_RELEASES, timeout=18)
