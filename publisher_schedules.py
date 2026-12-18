"""Read publisher schedules; reject incomplete/unrecognised pages.

The checked-in dates in official_schedules.py remain the safe fallback.
"""
import calendar
import logging
import re
from datetime import date, timedelta
import requests
from bs4 import BeautifulSoup

FED_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
ISM_URL = "https://www.ismworld.org/supply-management-news-and-reports/reports/rob-report-calendar/"
MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}

def get_html(url):
    response = requests.get(url, timeout=18, headers={"User-Agent": "PersonalEconomicCalendar/1.0"})
    response.raise_for_status()
    return response.text

def parse_fomc(html):
    soup = BeautifulSoup(html, "html.parser")
    result = set()
    # Restrict each year to its own section. Avoid confusing statement/minutes
    # release dates with meeting dates.
    headings = soup.find_all(re.compile("^h[1-6]$"))
    for heading in headings:
        label = heading.get_text(" ", strip=True)
        m = re.search(r"\b(20\d{2})\s+FOMC Meetings\b", label, re.I)
        if not m:
            continue
        year = int(m.group(1))
        nodes = []
        for node in heading.next_elements:
            if getattr(node, "name", None) in ("h2", "h3") and node is not heading:
                break
            if getattr(node, "name", None) in ("p", "div", "li"):
                text = node.get_text(" ", strip=True)
                if len(text) < 90:
                    nodes.append(text)
        # Pair a month label with the next day range, without searching far.
        for i, value in enumerate(nodes):
            month = MONTHS.get(value.lower())
            if not month:
                continue
            for next_value in nodes[i+1:i+5]:
                match = re.fullmatch(r"(\d{1,2})\s*[-–—]\s*(\d{1,2})\s*\*?", next_value)
                if match:
                    day = int(match.group(2))
                    try:
                        result.add(date(year, month, day))
                    except ValueError:
                        pass
                    break
    return sorted(result)

def parse_ism(html):
    """Parse the ISM publication table, ignoring forecasts and footnotes.

    ISM renders the table with ordinary or header cells depending on page
    template. Read its row values rather than relying on a specific <th>.
    """
    soup = BeautifulSoup(html, "html.parser")
    result = {"ISM Manufacturing PMI": [], "ISM Services PMI": []}
    month_names = "|".join(MONTHS)
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue
        heading = " ".join(rows[0].stripped_strings).lower()
        if "manufacturing" not in heading or "services" not in heading:
            continue
        year_heading = table.find_previous(re.compile("^h[1-6]$"))
        year_match = (re.match(r"^(20\d{2})\s+ISM PMI\b.*Release Dates$", year_heading.get_text(" ", strip=True), re.I)
                      if year_heading else None)
        for row in rows[1:]:
            cells = [cell.get_text(" ", strip=True)
                     for cell in row.find_all(["td", "th"], recursive=False)]
            if len(cells) < 3:
                continue
            match = re.fullmatch(r"\s*(" + month_names + r")(?:\s+(20\d{2}))?\s*", cells[0], re.I)
            if not match:
                continue
            month = MONTHS[match.group(1).lower()]
            year_text = match.group(2) or (year_match.group(1) if year_match else None)
            if year_text is None:
                continue
            for label, raw in zip(result, cells[1:3]):
                day = re.match(r"^\s*(\d{1,2})(?!\d)", raw)
                if day is None:
                    named = re.fullmatch(
                        r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+([A-Za-z]+)\.?\s+(\d{1,2})\s*\**",
                        raw, re.I)
                    if named is None or named.group(1).lower() not in {
                        calendar.month_name[month].lower(), calendar.month_abbr[month].lower()
                    }:
                        continue
                    number = named.group(2)
                else:
                    number = day.group(1)
                try:
                    result[label].append(date(int(year_text), month, int(number)))
                except ValueError:
                    continue
    return result

def official_dates(fallback_fomc, fallback_ism):
    fomc, ism = list(fallback_fomc), {k: list(v) for k, v in fallback_ism.items()}
    try:
        parsed = parse_fomc(get_html(FED_URL))
        years = {d.year for d in parsed}
        # Regular FOMC years have eight scheduled meetings. Reject any year
        # with implausibly many parsed dates (the page also lists archives).
        if parsed and all(7 <= sum(d.year == y for d in parsed) <= 9 for y in years):
            fomc = sorted(set(fomc) | set(parsed))
            logging.info("FOMC: %d official dates parsed", len(parsed))
        else:
            logging.warning("FOMC parser incomplete; retaining known dates")
    except Exception as exc:
        logging.warning("FOMC source unavailable; retaining known dates: %s", exc)
    try:
        parsed = parse_ism(get_html(ISM_URL))
        years = {d.year for dates in parsed.values() for d in dates}
        for year in sorted(years):
            by_label = {label: {d for d in dates if d.year == year} for label, dates in parsed.items()}
            # Require one date per month for each series. A partial or conflicting
            # year cannot replace verified dates, nor invalidate a different year.
            if not all(len(days) == len({d.month for d in days}) == 12 for days in by_label.values()):
                logging.warning("ISM %d schedule incomplete or inconsistent; retaining known dates", year)
                continue
            for label, days in by_label.items():
                ism[label] = sorted({d for d in ism[label] if d.year != year} | days)
            logging.info("ISM %d: %d official release dates parsed", year, sum(map(len, by_label.values())))
        if not years:
            logging.warning("ISM schedule unrecognised; retaining known dates")
    except Exception as exc:
        logging.warning("ISM source unavailable; retaining known dates: %s", exc)
    return fomc, ism


def parse_official_minutes_month(html, year, month):
    """Extract only announced FOMC Minutes entries from one Fed month page.

    Do not derive a date from the FOMC meeting calendar or the three-week rule.
    The date and 2:00 pm ET time must both appear in the official release list.
    """
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    start = text.find("FOMC Meetings")
    if start == -1:
        return []
    end_positions = [text.find(x, start + 1) for x in ("Beige Book", "Statistical Releases", "Other")]
    end_positions = [x for x in end_positions if x != -1]
    section = text[start:min(end_positions) if end_positions else start + 2000]
    dates = []
    matches = re.finditer(r"2:00\s*p\.m\.\s*FOMC Minutes\s*Meeting of\s+[A-Za-z]+\s+\d{1,2}\s*[-–]\s*\d{1,2}\s+(\d{1,2})\b", section, re.I)
    for m in matches:
        try:
            dates.append(date(year, month, int(m.group(1))))
        except ValueError:
            continue
    return sorted(set(dates))


def official_minutes_dates(now, fallback):
    """Fetch official Fed release schedules for current and next three months.

    Existing verified dates are retained during transient website outages.
    Newly announced dates appear without further GitHub code edits.
    """
    current = now.date()
    dates = set(fallback)
    first_month = current.year * 12 + current.month - 1
    for n in range(4):
        year, zero_month = divmod(first_month + n, 12)
        month = zero_month + 1
        url = f"https://www.federalreserve.gov/newsevents/{year}-{calendar.month_name[month].lower()}.htm"
        try:
            parsed = parse_official_minutes_month(get_html(url), year, month)
            dates.update(parsed)
            if parsed:
                logging.info("Official Fed FOMC minutes %d-%02d: %s", year, month, parsed)
        except Exception as exc:
            logging.warning("Fed minutes month unavailable %d-%02d: %s", year, month, exc)
    return sorted(dates)
