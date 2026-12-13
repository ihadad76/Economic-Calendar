"""Read explicitly scheduled Employment Situation dates and times from BLS."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

BLS_PAYROLL_URL = "https://www.bls.gov/schedule/news_release/empsit.htm"
NY = ZoneInfo("America/New_York")


def parse_payroll_schedule(html, today):
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find("h2", string="Schedule of Releases for the Employment Situation")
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


def get_payroll_schedule(session, today):
    response = session.get(BLS_PAYROLL_URL, timeout=18)
    response.raise_for_status()
    return parse_payroll_schedule(response.text, today)
