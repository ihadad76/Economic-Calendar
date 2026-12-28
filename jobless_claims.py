"""US DOL weekly claims release schedule. Official exceptions from the publication schedule, with verified fallback."""
import logging
import os
import re
import requests
from bs4 import BeautifulSoup
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from icalendar import Event, Alarm
from event_descriptions import event_description

NY = ZoneInfo("America/New_York")
SOURCE = "https://oui.doleta.gov/unemploy/archive.asp"
EXCEPTIONS = {
    date(2026, 11, 26): date(2026, 11, 25),
    date(2026, 12, 24): date(2026, 12, 23),
    date(2027, 11, 11): date(2027, 11, 10),
    date(2027, 11, 25): date(2027, 11, 24),
}
LABEL = "Weekly Jobless Claims (Initial + Continuing)"

def parse_dol_exceptions(html):
    """Accept only the identifiable publication exception table; fail on ambiguity."""
    soup = BeautifulSoup(html, "html.parser")
    if "Publication Schedule:" not in soup.get_text(" ", strip=True):
        return {}
    matches = []
    for table in soup.find_all("table"):
        rows = [[cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"], recursive=False)]
                for row in table.find_all("tr") if row.find_parent("table") is table]
        if rows and rows[0] == ["Release Date", "Release Time"]:
            matches.append(rows[1:])
    if len(matches) != 1 or not matches[0]:
        return {}
    result = {}
    for row in matches[0]:
        if len(row) != 2:
            return {}
        raw, clock = row
        if clock.upper() not in ("8:30 AM EST", "8:30 AM EDT", "8:30 AM ET", "08:30 AM EST", "08:30 AM EDT"):
            return {}
        try:
            clean = re.sub(r"(\d)(?:st|nd|rd|th)(?=,)", r"\1", raw)
            actual = datetime.strptime(clean, "%A, %B %d, %Y").date()
        except ValueError:
            return {}
        # The listed weekday must agree with the date. Only unambiguous
        # in-week shifts are supported; never extrapolate a holiday rule.
        if not clean.startswith(actual.strftime("%A") + ",") or actual.weekday() not in (2, 4):
            return {}
        nominal = actual + timedelta(days=3 - actual.weekday())
        if nominal in result and result[nominal] != actual:
            return {}
        result[nominal] = actual
    return result


def get_exceptions():
    try:
        response = requests.get(SOURCE, timeout=15)
        response.raise_for_status()
        live = parse_dol_exceptions(response.text)
    except requests.RequestException as exc:
        logging.warning("DOL publication schedule request failed: %s", exc)
        live = {}
    if not live:
        warning = "DOL exception schedule could not be verified; retaining verified Dec 27, 2026 snapshot."
        logging.warning(warning)
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(summary, "a", encoding="utf-8") as out:
                out.write(f"\n- {warning}\n")
        return EXCEPTIONS.copy()
    # Keep verified dates not yet in a newer table, and prefer explicit
    # publisher changes for the same nominal Thursday.
    return {**EXCEPTIONS, **live}


def add_jobless_claims(calendar, now):
    today = now.astimezone(NY).date()
    start_day = today - timedelta(days=7)
    end_day = today + timedelta(days=400)
    day = start_day
    added = 0
    exceptions = get_exceptions()
    while day <= end_day:
        if day.weekday() == 3:
            actual = exceptions.get(day, day)
            if start_day <= actual <= end_day:
                start = datetime.combine(actual, time(8, 30), tzinfo=NY)
                event = Event()
                event.add("uid", f"dol-weekly-claims-{day.isoformat()}@economic-calendar")
                event.add("summary", LABEL)
                event.add("dtstart", start)
                event.add("dtend", start + timedelta(minutes=15))
                event.add("dtstamp", now)
                event.add("description", event_description(LABEL, SOURCE,
                    "מועד קבוע: חמישי 08:30 שעון ניו יורק; חריגי חג לפי לוח DOL הרשמי. שינוי בלתי צפוי מחייב עדכון."))
                event.add("url", SOURCE)
                alarm = Alarm()
                alarm.add("action", "DISPLAY")
                alarm.add("description", LABEL + " in 30 minutes")
                alarm.add("trigger", timedelta(minutes=-30))
                event.add_component(alarm)
                calendar.add_component(event)
                added += 1
        day += timedelta(days=1)
    logging.info("DOL Weekly Jobless Claims: %d scheduled events added", added)
    return added
