import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from collector.client import AssemblyApiError
from collector.fetch import _fetch_newest_first, fetch_source
from collector.sources import SOURCES_BY_ID
from collector.storage import Store, SuspiciousEmptyResult
from tests.helpers import FakeClient, sample

SPEAKER = SOURCES_BY_ID["speaker"]  # full 방식
SEMINAR = SOURCES_BY_ID["seminar"]  # newest_first 방식


def speaker_row(day, text="일정"):
    return {"CONTENTS": f"{text} / 의장집무실", "SCHEDULEDATE": day, "SCHEDULETIME": "10:00"}


def seminar_row(day, title="세미나"):
    return sample("seminar") | {"SDATE": day, "TITLE": title}


class FullFetchTest(unittest.TestCase):
    def test_keeps_all_future_rows_without_limit(self):
        rows = [speaker_row("2027-06-01"), speaker_row("2026-12-02"), speaker_row("2026-11-01")]
        result = fetch_source(FakeClient(lambda c, p: rows), SPEAKER, date(2026, 12, 1))
        self.assertEqual(result.cover, ("2026-12-01", None))
        self.assertEqual([r["SCHEDULEDATE"] for r in result.rows], ["2027-06-01", "2026-12-02"])

    def test_cover_starts_at_oldest_available_date(self):
        # 공지처럼 최근 데이터만 주는 API: 가장 오래된 날짜 전은 조회했다고 보지 않음
        rows = [speaker_row("2026-12-02"), speaker_row("2026-11-01")]
        result = fetch_source(FakeClient(lambda c, p: rows), SPEAKER, date(2024, 5, 30))
        self.assertEqual(result.cover, ("2026-11-01", None))

    def test_no_rows_changes_nothing(self):
        result = fetch_source(FakeClient(lambda c, p: []), SPEAKER, date(2026, 12, 1))
        self.assertIsNone(result.cover)


class NewestFirstFetchTest(unittest.TestCase):
    def test_stops_after_reaching_older_dates(self):
        rows = [seminar_row(d) for d in ("2027-03-01", "2026-12-10", "2026-12-01", "2026-11-30", "2026-11-01", "2026-10-01")]
        client = FakeClient(lambda c, p: rows)
        result = _fetch_newest_first(client, SEMINAR, "2026-12-01", size=2)
        self.assertEqual([r["SDATE"] for r in result.rows], ["2027-03-01", "2026-12-10", "2026-12-01"])
        self.assertEqual([c[2] for c in client.calls], [1, 2])  # 3페이지는 받지 않음
        self.assertEqual(result.cover, ("2026-12-01", None))

    def test_reads_everything_when_all_rows_are_recent(self):
        rows = [seminar_row(d) for d in ("2026-12-10", "2026-12-05", "2026-12-03")]
        client = FakeClient(lambda c, p: rows)
        result = _fetch_newest_first(client, SEMINAR, "2026-12-01", size=2)
        self.assertEqual(len(result.rows), 3)
        self.assertEqual(len(client.calls), 2)

    def test_wrong_order_fails_instead_of_missing_rows(self):
        rows = [seminar_row(d) for d in ("2026-12-10", "2026-11-01", "2026-12-20")]
        with self.assertRaisesRegex(AssemblyApiError, "순서"):
            _fetch_newest_first(FakeClient(lambda c, p: rows), SEMINAR, "2026-10-01")

    def test_total_change_during_paging_fails(self):
        totals = iter([3, 4])

        class Changing(FakeClient):
            def get_page(self, code, params, page=1, size=1000):
                rows = [seminar_row("2026-12-10"), seminar_row("2026-12-09")]
                return next(totals), rows[(page - 1) * size: page * size]

        with self.assertRaisesRegex(AssemblyApiError, "바뀌었습니다"):
            _fetch_newest_first(Changing(None), SEMINAR, "2026-01-01", size=1)

    def test_undated_rows_are_dropped(self):
        rows = [seminar_row("2026-12-10"), seminar_row("미정"), seminar_row("2026-12-02")]
        result = _fetch_newest_first(FakeClient(lambda c, p: rows), SEMINAR, "2026-12-01")
        self.assertEqual((len(result.rows), result.dropped), (2, 1))


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def dates(self, month, source="speaker"):
        field = SOURCES_BY_ID[source].date_field
        return [r[field] for r in self.store.load_raw(source, month)]

    def test_replace_from_start_keeps_older_history(self):
        old = [speaker_row(d, "옛") for d in ("2026-11-10", "2026-11-28", "2026-12-02")]
        self.store.replace_range(SPEAKER, ("2026-11-01", None), old)

        new = [speaker_row("2026-11-29", "새"), speaker_row("2026-12-05", "새")]
        saved = self.store.replace_range(SPEAKER, ("2026-11-26", None), new)

        self.assertEqual(self.dates("2026-11"), ["2026-11-10", "2026-11-29"])  # 11/10은 시작일 전이라 유지
        self.assertEqual(self.dates("2026-12"), ["2026-12-05"])  # 12/2는 사라짐
        self.assertEqual((saved["before"], saved["after"], saved["end"]), (2, 2, "2026-12-05"))

    def test_far_future_item_removed_from_api_disappears(self):
        self.store.replace_range(SPEAKER, ("2026-12-01", None),
                                 [speaker_row("2026-12-02"), speaker_row("2027-05-01")])
        self.store.replace_range(SPEAKER, ("2026-12-01", None), [speaker_row("2026-12-02")])
        self.assertEqual(self.dates("2027-05"), [])
        self.assertFalse(self.store.raw_path("speaker", "2027-05").exists())

    def test_unchanged_data_reports_no_change(self):
        rows = [speaker_row("2026-12-02")]
        self.store.replace_range(SPEAKER, ("2026-12-01", None), rows)
        saved = self.store.replace_range(SPEAKER, ("2026-12-01", None), rows)
        self.assertEqual(saved["changed_months"], [])

    def test_suspicious_empty_result_is_refused(self):
        self.store.replace_range(SPEAKER, ("2026-12-01", None), [speaker_row("2026-12-20")])
        with self.assertRaises(SuspiciousEmptyResult):
            self.store.replace_range(SPEAKER, ("2026-12-01", None), [])
        self.assertEqual(self.dates("2026-12"), ["2026-12-20"])
        # 짧은 기간(7일 미만)이 비는 것은 정상으로 봄
        self.store.replace_range(SPEAKER, ("2026-12-18", None), [])
        self.assertEqual(self.dates("2026-12"), [])

    def test_rows_before_start_are_rejected(self):
        with self.assertRaises(ValueError):
            self.store.replace_range(SPEAKER, ("2026-12-01", None), [speaker_row("2026-11-30")])

    def test_rebuild_events(self):
        self.store.replace_range(SPEAKER, ("2026-12-01", None),
                                 [speaker_row("2026-12-03", "나중"), speaker_row("2026-12-02", "먼저")])
        self.store.replace_range(SEMINAR, ("2026-12-10", None), [sample("seminar")])
        self.store.rebuild_events()

        data = json.loads(self.store.root.joinpath("events", "2026-12.json").read_text(encoding="utf-8"))
        self.assertEqual(data["count"], 3)
        self.assertEqual([e["title"] for e in data["events"]][:2], ["먼저", "나중"])
        index = json.loads(self.store.root.joinpath("events", "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["months"], {"2026-12": 3})


if __name__ == "__main__":
    unittest.main()
