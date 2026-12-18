import calendar
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from icalendar import Calendar
from official_schedules import add_official_schedules, ISM_DAYS_2027
from publisher_schedules import official_dates, parse_ism

MAN = "ISM Manufacturing PMI"
SVC = "ISM Services PMI"
HEAD = "<table><tr><th>Month</th><th>Manufacturing PMI</th><th>Services PMI</th></tr>"
JAN = "<tr><th>January</th><td>Tuesday, Jan. 5*</td><td>Thursday, Jan. 7</td></tr>"


class TestISM(unittest.TestCase):
    def test_legacy_dates(self):
        html = HEAD + "<tr><th>December 2026</th><td>1*</td><td>3</td></tr></table>"
        self.assertEqual(parse_ism(html), {MAN: [date(2026, 12, 1)], SVC: [date(2026, 12, 3)]})

    def test_heading_year_holiday_and_forecast(self):
        html = "<h3>2027 ISM PMI<sup>&reg;</sup> Reports Release Dates</h3>" + HEAD + JAN + (
            "<tr><td>SC Planning Forecast</td><td>Monday, May 17</td><td>Monday, May 17</td></tr>"
            "<tr><td>February</td><td>Thursday, Jan. 7</td><td>Wednesday, Feb. 30</td></tr></table>")
        self.assertEqual(parse_ism(html), {MAN: [date(2027, 1, 5)], SVC: [date(2027, 1, 7)]})

    def test_partial_calendar_does_not_replace_fallback(self):
        fallback = {MAN: [date(2027, 1, 5)], SVC: [date(2027, 1, 7)]}
        html = "<h3>2027 ISM PMI Reports Release Dates</h3>" + HEAD + JAN.replace("5*", "4*") + "</table>"
        with patch("publisher_schedules.get_html", return_value=html):
            self.assertEqual(official_dates([], fallback)[1], fallback)

    def test_complete_years_accept_latest_official_dates_without_duplicates(self):
        html = HEAD + "".join(f"<tr><th>{calendar.month_name[m]} 2027</th><td>1</td><td>3</td></tr>"
                              for m in range(1, 13)) + "</table>"
        fallback = {MAN: [date(2026, 12, 1), date(2027, 1, 5)], SVC: [date(2027, 1, 7)]}
        with patch("publisher_schedules.get_html", return_value=html):
            got = official_dates([], fallback)[1]
        self.assertEqual(got[MAN][:2], [date(2026, 12, 1), date(2027, 1, 1)])
        self.assertEqual(len(got[MAN]), 13)

    def test_offline_feed_retains_exact_published_fallback_and_alarm(self):
        cal = Calendar()
        now = datetime(2026, 12, 8, tzinfo=timezone.utc)
        with patch("publisher_schedules.get_html", side_effect=ValueError("offline")):
            add_official_schedules(cal, now)
        events = {str(e["summary"]): e for e in cal.walk("VEVENT")
                  if str(e["summary"]) in ISM_DAYS_2027 and e.decoded("dtstart").month == 1}
        for label, day in [(MAN, 5), (SVC, 7)]:
            self.assertEqual(events[label].decoded("dtstart"), datetime(2027, 1, day, 15, tzinfo=timezone.utc))
            self.assertEqual(events[label].walk("VALARM")[0].decoded("trigger"), -timedelta(minutes=30))
