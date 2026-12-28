import tempfile
import unittest
from contextlib import ExitStack
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from icalendar import Calendar

import calendar_builder as builder
from bls_payroll import BLS_PAYROLL_URL, parse_payroll_schedule

HTML = """<h2>Schedule of Releases for the Employment Situation</h2><hr>
<table class="release-list"><thead><tr><th>Reference Month</th>
<th>Release Date</th><th>Release Time</th></tr></thead><tbody>
<tr><td>November 2026</td><td>Dec. 04, 2026</td><td>08:30 AM</td></tr>
<tr><td>December 2026</td><td>Jan. 08, 2027</td><td>08:30 AM</td></tr>
<tr><td>January 2027</td><td>Not announced</td><td>08:30 AM</td></tr>
</tbody></table>"""
NOW = datetime(2026, 12, 12, 13, tzinfo=timezone.utc)
START = datetime(2027, 1, 8, 13, 30, tzinfo=timezone.utc)


class PayrollTest(unittest.TestCase):
    def run_builder(self, fred_days, html=HTML, check_flash=False, forbidden=False):
        ids = [10, 46, 50, 54, 53]
        def fred(session, path, key, **kwargs):
            if path == "/releases":
                return {"releases": [
                    {"name": name, "id": ident}
                    for name, ident in zip(builder.RELEASES, ids)
                ]}
            days = fred_days if kwargs["release_id"] == 50 else ["2026-12-15"]
            return {"release_dates": [{"date": day} for day in days]}

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as ctx:
            output, summary = Path(tmp) / "out.ics", Path(tmp) / "summary"
            ctx.enter_context(patch.dict(builder.os.environ, {
                "FRED_API_KEY": "fixture", "GITHUB_STEP_SUMMARY": str(summary)}))
            ctx.enter_context(patch.object(builder, "OUTPUT", output))
            clock = ctx.enter_context(patch.object(builder, "datetime", wraps=datetime))
            clock.now.return_value = NOW
            ctx.enter_context(patch.object(builder, "request_json", side_effect=fred))
            ctx.enter_context(patch.object(builder, "publisher_schedules", return_value={}))
            ctx.enter_context(patch.object(builder.requests, "Session"))
            client = builder.requests.Session.return_value
            client.get.return_value = Mock(text=html)
            if forbidden:
                client.get.return_value.raise_for_status.side_effect = requests.HTTPError("403")
            for source in ("add_official_schedules", "add_market_holidays",
                           "add_confirmed_earnings", "add_chair_speeches"):
                ctx.enter_context(patch.object(builder, source, return_value=0))
            def add_claims(cal, now):
                from icalendar import Event
                event = Event()
                event.add("summary", "Initial Jobless Claims (fixture)")
                event.add("uid", "claims-fixture")
                event.add("dtstart", datetime(2026, 12, 17, 13, 30, tzinfo=timezone.utc))
                cal.add_component(event)
                return 1
            ctx.enter_context(patch.object(builder, "add_jobless_claims", side_effect=add_claims))
            if check_flash:
                ctx.enter_context(patch("spglobal_pmi.requests.get", side_effect=requests.HTTPError("403")))
            else:
                ctx.enter_context(patch.object(builder, "add_spglobal_pmi", return_value=0))
            builder.main()
            events = Calendar.from_ical(output.read_bytes()).walk("VEVENT")
            self.assertTrue(any(str(e["summary"]).startswith("PPI") for e in events))
            self.assertTrue(any(str(e["summary"]).startswith("Initial Jobless Claims") for e in events))
            return events, client.get, summary.read_text() if summary.exists() else ""

    def test_official_fallback_before_empty_guard(self):
        with patch("bls_payroll.VERIFIED_RELEASES", (date(2027, 1, 8),)):
            events, get, summary = self.run_builder(["2026-12-04"])
        get.assert_called_once_with(BLS_PAYROLL_URL, timeout=18)
        payroll = [e for e in events if str(e["summary"]) == "NFP + Unemployment"]
        self.assertEqual(len(payroll), 1)
        event = payroll[0]
        self.assertEqual(event["uid"], "fred-50-2027-01-08@economic-calendar")
        self.assertEqual(event.decoded("dtstart"), START)
        self.assertEqual(event.walk("VALARM")[0].decoded("trigger").total_seconds(), -1800)
        self.assertEqual(event["url"], BLS_PAYROLL_URL)
        self.assertIn("live BLS schedule", summary)

    def test_partial_fred_still_fetches_and_deduplicates(self):
        events, get, _ = self.run_builder(["2026-12-04", "2027-01-08"])
        get.assert_called_once_with(BLS_PAYROLL_URL, timeout=18)
        payroll = [e for e in events if str(e["summary"]) == "NFP + Unemployment"]
        self.assertEqual(len(payroll), 12)
        self.assertEqual(len({str(e["uid"]) for e in payroll}), 12)
        self.assertIn("fred-50-2027-04-02@economic-calendar", {str(e["uid"]) for e in payroll})

    def test_live_reference_month_shift_replaces_snapshot(self):
        events, _, _ = self.run_builder(["2027-01-08"], HTML.replace("Jan. 08, 2027", "Feb. 01, 2027"))
        payroll = [e for e in events if str(e["summary"]) == "NFP + Unemployment"]
        uids = {str(e["uid"]) for e in payroll}
        self.assertEqual(len(payroll), 12)
        self.assertNotIn("fred-50-2027-01-08@economic-calendar", uids)
        self.assertIn("fred-50-2027-02-01@economic-calendar", uids)
        self.assertIn("fred-50-2027-02-05@economic-calendar", uids)

    def test_conflicting_fred_date_is_not_a_second_alert(self):
        events, _, summary = self.run_builder(["2027-01-07", "2027-01-08"])
        payroll = [e for e in events if str(e["summary"]) == "NFP + Unemployment"]
        self.assertEqual(len(payroll), 12)
        self.assertNotIn("fred-50-2027-01-07@economic-calendar", {str(e["uid"]) for e in payroll})
        self.assertIn("conflicting FRED dates", summary)

    def test_missing_sources_still_prevents_publication(self):
        with patch("bls_payroll.VERIFIED_RELEASES", (date(2026, 12, 4),)):
            with self.assertRaisesRegex(RuntimeError, "preserving previous feed"):
                self.run_builder(["2026-12-04"], forbidden=True)

    def test_ci_403_uses_only_verified_bls_snapshot(self):
        events, _, summary = self.run_builder(["2026-12-04"], forbidden=True)
        payroll = [e for e in events if str(e["summary"]) == "NFP + Unemployment"]
        self.assertEqual(len(payroll), 12)
        january = payroll[0]
        self.assertEqual(january.decoded("dtstart"), START)
        self.assertEqual(january.walk("VALARM")[0].decoded("trigger").total_seconds(), -1800)
        self.assertIn("verified BLS snapshot", summary)

    def test_parser_requires_explicit_valid_date_and_time(self):
        self.assertEqual(parse_payroll_schedule(HTML, date(2026, 12, 12)), {START.date(): START})
        self.assertEqual(parse_payroll_schedule(HTML.replace("08:30 AM", "TBD"), date(2026, 12, 12)), {})
