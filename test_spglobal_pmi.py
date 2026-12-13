import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from icalendar import Calendar

import spglobal_pmi as pmi


def utc(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


class PMITest(unittest.TestCase):
    def test_publisher_403_uses_confirmed_flash_and_finals(self):
        now = utc("2026-12-07T12:00:00")
        with patch.object(pmi.requests, "get", side_effect=requests.HTTPError("403")), \
             patch.object(pmi, "fetch_flash_backup") as backup:
            cal = Calendar()
            self.assertGreater(pmi.add_spglobal_pmi(cal, now), 0)
            flash = [e for e in cal.walk("VEVENT") if "(Flash)" in str(e["summary"])]
            self.assertEqual(len(flash), 2)
            self.assertTrue(all(e.decoded("dtstart") == utc("2026-12-16T14:45:00") for e in flash))
            self.assertTrue(all(e.walk("VALARM")[0].decoded("trigger").total_seconds() == -1800 for e in flash))
            backup.assert_not_called()

    def test_403_and_no_backup_timestamp_does_not_invent_a_date(self):
        with patch.object(pmi.requests, "get", side_effect=requests.HTTPError("403")), \
             patch.object(pmi, "verified_fallback", return_value=[]), \
             patch.object(pmi, "fetch_flash_backup", side_effect=ValueError("No explicit next-release timestamp")) as backup:
            self.assertEqual(pmi.load_releases(utc("2027-01-15")), [])
            backup.assert_called_once()

    def test_stale_success_attempts_explicit_backup(self):
        html = "<p>2026</p><p>December 1</p><p>14:45 UTC</p><p>S&amp;P Global US Manufacturing PMI</p>"
        response = Mock(text=html)
        now = utc("2027-01-15")
        flash = [(label, utc("2027-01-22T14:45:00")) for label in pmi.COVERAGE_GROUPS["Flash"]]
        with patch.object(pmi.requests, "get", return_value=response), \
             patch.object(pmi, "fetch_flash_backup", return_value=flash) as backup:
            releases = pmi.load_releases(now)
            self.assertTrue(all(item in releases for item in flash))
            backup.assert_called_once_with(now)

    def test_official_date_overrides_fallback_in_same_month(self):
        html = "<p>2026</p><p>December 17</p><p>14:45 UTC</p><p>S&amp;P Global Flash US PMI</p>"
        with patch.object(pmi.requests, "get", return_value=Mock(text=html)):
            releases = pmi.load_releases(utc("2026-12-07"))
        month_flash = {t for label, t in releases if "(Flash)" in label and t.month == 12}
        self.assertEqual(month_flash, {utc("2026-12-17T14:45:00")})

    def test_each_missing_series_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "summary"
            with patch.dict(pmi.os.environ, {"GITHUB_STEP_SUMMARY": str(path)}):
                missing = pmi.record_coverage([], utc("2026-12-07"))
            self.assertEqual(missing, ["Flash", "Final Manufacturing", "Final Services"])
            self.assertEqual(path.read_text().count("WARNING:"), 3)
