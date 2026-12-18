"""Read explicitly scheduled Employment Situation dates and times from BLS."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

BLS_PAYROLL_URL = "https://www.bls.gov/schedule/news_release/empsit.htm"
NY = ZoneInfo("America/New_York")
# Published BLS release times, checked 2026-12-13 at BLS_PAYROLL_URL.
VERIFIED_RELEASES = (date(2027, 1, 8), date(2027, 2, 5), date(2027, 3, 5))


def parse_bls_schedule(html, today, release_name):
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
        release_date = cells[1].get_text(strip=True).replace(".", "")
        release_time = cells[2].get_text(strip=True)
        try:
            start = datetime.strptime(
                f"{release_date} {release_time}", "%b %d, %Y %I:%M %p"
            ).replace(tzinfo=NY)
        except ValueError:
            continue
        if today <= start.date() <= today + timedelta(days=400):
            if start.date() in starts and starts[start.date()] != start:
                return {}
            starts[start.date()] = start
    return starts


def parse_payroll_schedule(html, today):
    return parse_bls_schedule(html, today, "Employment Situation")


def get_payroll_schedule(session, today):
    try:
        response = session.get(BLS_PAYROLL_URL, timeout=18)
        response.raise_for_status()
        schedule = parse_payroll_schedule(response.text, today)
    except requests.RequestException:
        schedule = {}
    if schedule:
        return schedule, "live BLS schedule"
    return {
        day: datetime.combine(day, time(8, 30), tzinfo=NY)
        for day in VERIFIED_RELEASES
        if today <= day <= today + timedelta(days=400)
    }, "verified BLS snapshot (2026-12-13)"
