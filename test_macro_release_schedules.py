from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import requests
from icalendar import Calendar

import calendar_builder as builder
from macro_release_schedules import BEA_NAMES, BEA_URL, BLS_URLS, parse_bea_schedule, publisher_schedules

TODAY = date(2026, 12, 18)


def markup(name, day):
    return f"""<h2>Schedule of Releases for the {name}</h2><hr>
    <table class="release-list"><thead><tr>
    <th>Reference Month</th><th>Release Date</th><th>Release Time</th>
    </tr></thead><tbody><tr><td>December 2026</td>
    <td>Jan. {day}, 2027</td><td>08:30 AM</td></tr></tbody></table>"""


class MacroSchedulesTest(unittest.TestCase):
    def test_publisher_parsing_and_labels(self):
        def get(url, timeout):
            if url == BEA_URL:
                return Mock(json=lambda: {name: {"release_dates": ["2027-01-28T13:30:00+00:00"]} for name in BEA_NAMES})
            for name, day in zip(BLS_URLS, (13, 14)):
                if url == BLS_URLS[name]:
                    return Mock(text=markup(name, day))
            raise AssertionError(url)
        parsed = publisher_schedules(Mock(get=get), TODAY)
        for name, day in zip((*BLS_URLS, *BEA_NAMES), (13, 14, 28, 28)):
            starts, _, source = parsed[name]
            self.assertEqual(starts[date(2027, 1, day)].astimezone(timezone.utc).hour, 13)
            self.assertEqual(source, "live publisher schedule" if name in BEA_NAMES else "live BLS schedule + verified snapshot (2026-12-27)")

    def test_blocked_and_stale_sources(self):
        blocked = Mock(headers={})
        blocked.get.side_effect = requests.HTTPError("403")
        self.assertTrue(all(starts for starts, _, _ in publisher_schedules(blocked, TODAY).values()))
        after = publisher_schedules(blocked, date(2027, 1, 29))
        self.assertTrue(all(len(after[name][0]) == 11 for name in BLS_URLS))
        self.assertTrue(all(not after[name][0] for name in BEA_NAMES))

    def test_bea_dst_and_invalid_time(self):
        name = BEA_NAMES[0]
        self.assertEqual(parse_bea_schedule({name: {"release_dates": ["2027-06-25T12:30:00+00:00"]}}, name, TODAY)[date(2027, 6, 25)].hour, 8)
        self.assertEqual(parse_bea_schedule({name: {"release_dates": ["2027-06-25T12:30:00"]}}, name, TODAY), {})
        self.assertEqual(parse_bea_schedule({name: {"release_dates": ["2027-06-25T12:30:00+00:00", "2027-06-25T13:30:00+00:00"]}}, name, TODAY), {})

    def test_builder_restores_calendar_and_deduplicates(self):
        ids = {"Consumer Price Index": 10, "Producer Price Index": 46,
               "Employment Situation": 50, "Gross Domestic Product": 53, "Personal Income and Outlays": 54}
        # February present with January absent; CPI must still receive the January event.
        fred = {10: ["2027-02-11"], 46: ["2026-12-15", "2027-01-14"],
                50: ["2027-01-08"], 53: [], 54: ["2026-12-23"]}
        def get(_, path, key, **kwargs):
            if path == "/releases":
                return {"releases": [{"id": i, "name": n} for n, i in ids.items()]}
            return {"release_dates": [{"date": d} for d in fred[kwargs["release_id"]]]}
        blocked = Mock(headers={})
        blocked.get.side_effect = requests.HTTPError("403")
        supplemental = ("add_official_schedules", "add_spglobal_pmi", "add_jobless_claims",
                        "add_market_holidays", "add_confirmed_earnings", "add_chair_speeches")
        with TemporaryDirectory() as d, patch.dict("os.environ", {"FRED_API_KEY": "fixture"}), patch.multiple(builder, **{name: Mock(return_value=0) for name in supplemental}), patch.object(builder, "request_json", side_effect=get), patch.object(builder.requests, "Session", return_value=blocked), patch.object(builder, "OUTPUT", Path(d) / "calendar.ics"), patch.object(builder, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
            builder.main()
            events = Calendar.from_ical(builder.OUTPUT.read_bytes()).walk("VEVENT")
        uids = [str(event["UID"]) for event in events]
        self.assertEqual(len(uids), len(set(uids)))
        for id_, feb_day in ((10, 11), (46, 12)):
            uid = f"fred-{id_}-2027-02-{feb_day:02d}@economic-calendar"
            event = events[uids.index(uid)]
            self.assertEqual(event.decoded("DTSTART").astimezone(timezone.utc).strftime("%H:%M"), "13:30")
            self.assertEqual(event.walk("VALARM")[0].decoded("TRIGGER"), timedelta(minutes=-30))
        for id_, day in ((10, 13), (46, 14), (50, 8), (53, 28), (54, 28)):
            uid = f"fred-{id_}-2027-01-{day:02d}@economic-calendar"
            event = events[uids.index(uid)]
            self.assertEqual(event.decoded("DTSTART").astimezone(timezone.utc).strftime("%H:%M"), "13:30")
            self.assertEqual(event.walk("VALARM")[0].decoded("TRIGGER"), timedelta(minutes=-30))
