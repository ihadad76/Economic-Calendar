from datetime import date, datetime, timezone, timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

import requests
from icalendar import Calendar
from jobless_claims import EXCEPTIONS, add_jobless_claims, get_exceptions, parse_dol_exceptions

ROWS = [
    "Wednesday, November 25, 2026", "Wednesday, December 23rd, 2026",
    "Wednesday, November 10, 2027", "Wednesday, November 24, 2027",
]
def markup(rows=ROWS):
    return '<p>Publication Schedule:</p><table><tr><th>Release Date</th><th>Release Time</th></tr>' + ''.join(
        f'<tr><td>{row}</td><td>8:30 AM EST</td></tr>' for row in rows
    ) + '</table>'

class ClaimsTest(TestCase):
    def test_official_rows(self):
        self.assertEqual(parse_dol_exceptions(markup()), EXCEPTIONS)
        self.assertEqual(parse_dol_exceptions(markup().replace("Publication Schedule:", "Other")), {})
        self.assertEqual(parse_dol_exceptions(markup([])), {})
        self.assertEqual(parse_dol_exceptions(markup(["Tuesday, December 23rd, 2026"])), {})
        self.assertEqual(parse_dol_exceptions(markup().replace("8:30 AM EST", "TBD")), {})

    def test_fallback(self):
        for response in [requests.Timeout("blocked"), Mock(text="<html>unknown table</html>")]:
            with patch("jobless_claims.requests.get") as get:
                if isinstance(response, Exception):
                    get.side_effect = response
                else:
                    get.return_value = response
                self.assertEqual(get_exceptions(), EXCEPTIONS)

    def test_live_new_exception(self):
        with patch("jobless_claims.requests.get", return_value=Mock(text=markup(["Wednesday, December 30, 2026"]))):
            actual = get_exceptions()
        self.assertEqual(actual[date(2026,12,31)], date(2026,12,30))

    def test_calendar_dedup_uid_and_alarm(self):
        with patch("jobless_claims.get_exceptions", return_value=EXCEPTIONS):
            cal = Calendar()
            add_jobless_claims(cal, datetime(2026,12,27,12,tzinfo=timezone.utc))
        events = cal.walk("VEVENT")
        dates = {e.decoded("dtstart").date():e for e in events}
        self.assertEqual(len(dates), len(events))
        self.assertNotIn(date(2026,12,24), dates)
        for actual, nominal in [(date(2026,12,23),date(2026,12,24)),
                                (date(2026,12,31),date(2026,12,31)),
                                (date(2027,1,7),date(2027,1,7)),
                                (date(2027,11,10),date(2027,11,11)),
                                (date(2027,11,24),date(2027,11,25))]:
            e = dates[actual]
            self.assertEqual(str(e["uid"]), f"dol-weekly-claims-{nominal}@economic-calendar")
            self.assertEqual(e.decoded("dtstart").astimezone(timezone.utc).strftime("%H:%M"),"13:30")
            self.assertEqual(e.walk("VALARM")[0].decoded("trigger"),timedelta(minutes=-30))
