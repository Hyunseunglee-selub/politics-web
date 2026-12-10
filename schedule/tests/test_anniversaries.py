import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from collector.anniversaries import dates_of, expand, load
from collector.export import FIELDS, export

TABLE = {"음력 5월 5일": {"2026": "2026-06-19", "2027": "2027-06-09"}, "동지": {"2026": "2026-12-22"}}


def d(rule, first=2026, last=2027, missing=None):
    return [x.isoformat() for x in dates_of(rule, first, last, TABLE, missing)]


class RuleTest(unittest.TestCase):
    def test_fixed(self):
        self.assertEqual(d("3월 1일"), ["2026-03-01", "2027-03-01"])

    def test_nth_and_last_weekday(self):
        self.assertEqual(d("3월 넷째 금요일"), ["2026-03-27", "2027-03-26"])
        self.assertEqual(d("3월 마지막 토요일"), ["2026-03-28", "2027-03-27"])
        self.assertEqual(d("5월 둘째 토요일"), ["2026-05-09", "2027-05-08"])
        self.assertEqual(d("11월 셋째 수요일"), ["2026-11-18", "2027-11-17"])

    def test_last_day(self):
        self.assertEqual(d("2월 마지막 날", 2027, 2028), ["2027-02-28", "2028-02-29"])

    def test_every_n_years(self):
        self.assertEqual(d("10월 20일 (5년마다: 2030년, 2035년 …)", 2026, 2036), ["2030-10-20", "2035-10-20"])

    def test_year_table(self):
        self.assertEqual(d("음력 5월 5일 (단오)"), ["2026-06-19", "2027-06-09"])
        # 표에 없는 해는 그해만 빼고 알립니다.
        missing = []
        self.assertEqual(d("동지", missing=missing), ["2026-12-22"])
        self.assertEqual(missing, [2027])
        with self.assertRaises(ValueError):
            d("음력 6월 15일 (유두)")  # 표에 없는 규칙

    def test_bad_rules(self):
        for rule in ("", "매월 1일", "2월 30일", "13월 1일"):
            with self.assertRaises(ValueError):
                d(rule)


class ExpandTest(unittest.TestCase):
    def test_events_and_problems(self):
        doc = {"year_dates": TABLE, "anniversaries": [
            {"rule": "3월 1일", "title": "3·1절", "category": "국경일"},
            {"rule": "아무 날", "title": "틀린 규칙", "category": ""},
            {"rule": "3월 2일", "title": ""},
        ]}
        events, problems = expand(doc, date(2026, 1, 1), date(2026, 12, 31))
        self.assertEqual([(e["date"], e["title"], e["subtype"], e["type"]) for e in events],
                         [("2026-03-01", "3·1절", "국경일", "기념일")])
        self.assertEqual(list(events[0]), FIELDS)
        self.assertNotIn(None, events[0].values())
        self.assertEqual(len(problems), 2)
        # 같은 기념일·같은 날은 언제나 같은 id
        again, _ = expand(doc, date(2026, 1, 1), date(2026, 12, 31))
        self.assertEqual(events[0]["id"], again[0]["id"])

    def test_broken_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.json"
            path.write_text("{ 틀림", encoding="utf-8")
            doc, problems = load(path)
            self.assertIsNone(doc)
            self.assertEqual(len(problems), 1)


class ExportWithAnniversariesTest(unittest.TestCase):
    def _setup(self, tmp):
        (tmp / "events").mkdir()
        row = {"id": "p1", "source": "plenary", "kind": "본회의", "date": "2026-12-08", "start_time": "10:00",
               "end_time": None, "time_text": "", "title": "본회의", "committee": "", "location": "", "host": "",
               "description": "", "url": "", "ref": None, "extra": {}}
        (tmp / "events" / "2026-12.json").write_text(json.dumps({"events": [row]}), encoding="utf-8")
        manual_dir = tmp / "manual"
        manual_dir.mkdir()
        return manual_dir

    def test_added_not_tracked_and_kept_when_file_breaks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            manual_dir = self._setup(tmp)
            out = tmp / "out"
            path = manual_dir / "anniversaries.json"
            path.write_text(json.dumps({"anniversaries": [
                {"rule": "12월 10일", "title": "세계 인권의 날", "category": "국제기념일"},
                {"rule": "12월 8일", "title": "가상의 날", "category": "생활·기타"}]}, ensure_ascii=False),
                encoding="utf-8")
            today = date(2026, 12, 8)
            export(tmp / "events", {}, out, today, "T1", None, manual_dir)
            events = json.loads((out / "schedule.json").read_text(encoding="utf-8"))["events"]
            # 시각이 있는 국회 일정이 먼저, 기념일은 그날 맨 뒤
            self.assertEqual([(e["date"], e["type"]) for e in events if e["date"] == "2026-12-08"],
                             [("2026-12-08", "본회의"), ("2026-12-08", "기념일")])
            self.assertEqual(sum(e["title"] == "세계 인권의 날" for e in events), 2)  # 2026, 2027년

            # 목록에서 지우면 취소로 남지 않고 그냥 없어집니다.
            path.write_text(json.dumps({"anniversaries": [
                {"rule": "12월 10일", "title": "세계 인권의 날", "category": "국제기념일"}]}, ensure_ascii=False),
                encoding="utf-8")
            result = export(tmp / "events", {}, out, today, "T2", None, manual_dir)
            events = json.loads((out / "schedule.json").read_text(encoding="utf-8"))["events"]
            self.assertFalse([e for e in events if e["title"] == "가상의 날"])
            self.assertEqual(result["tracked"]["cancelled"], 0)

            # 파일이 깨지면 지난번 기념일을 그대로 두고 한 번 알립니다.
            path.write_text("{", encoding="utf-8")
            result = export(tmp / "events", {}, out, today, "T3", None, manual_dir)
            events = json.loads((out / "schedule.json").read_text(encoding="utf-8"))["events"]
            self.assertEqual(sum(e["type"] == "기념일" for e in events), 2)
            self.assertEqual([a["title"] for a in result["alerts"]], ["[확인 필요] 기념일 목록 오류"])
            result = export(tmp / "events", {}, out, today, "T4", None, manual_dir)
            self.assertEqual(result["alerts"], [])

    def test_api_dates_take_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            manual_dir = self._setup(tmp)
            out = tmp / "out"
            (manual_dir / "anniversaries.json").write_text(json.dumps({
                "year_dates": {"동지": {"2026": "2026-12-21"}},
                "anniversaries": [{"rule": "동지", "title": "동지", "category": "명절"}]}, ensure_ascii=False),
                encoding="utf-8")
            api = {"동지": {"2026": "2026-12-22", "2027": "2027-12-22"}, "모르는 날": {"2026": "2026-01-01"}}
            result = export(tmp / "events", {}, out, date(2026, 12, 8), "T1", None, manual_dir, None, api)
            events = json.loads((out / "schedule.json").read_text(encoding="utf-8"))["events"]
            self.assertEqual([e["date"] for e in events if e["title"] == "동지"], ["2026-12-22", "2027-12-22"])
            self.assertEqual(result["alerts"], [])

    def test_holidays_listed_apart_from_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            manual_dir = self._setup(tmp)
            out = tmp / "out"
            (manual_dir / "anniversaries.json").write_text('{"anniversaries": []}', encoding="utf-8")
            today = date(2026, 12, 8)
            holidays = {"2027": [{"date": "2027-01-01", "name": "1월1일"}],
                        "2026": [{"date": "2026-12-25", "name": "기독탄신일"}]}
            export(tmp / "events", {}, out, today, "T1", None, manual_dir, None, None, holidays)
            doc = json.loads((out / "schedule.json").read_text(encoding="utf-8"))
            self.assertEqual(list(doc), ["updated_at", "failed_sources", "holidays", "events"])
            self.assertEqual(doc["holidays"], [{"date": "2026-12-25", "name": "기독탄신일"},
                                               {"date": "2027-01-01", "name": "1월1일"}])
            self.assertFalse([e for e in doc["events"] if e["title"] == "기독탄신일"])
            # 지난 달 파일에는 공휴일 항목이 없습니다.
            for path in (out / "schedule-archive").glob("*.json"):
                self.assertNotIn("holidays", json.loads(path.read_text(encoding="utf-8")))

            # API 값이 없으면 지난번 목록을 그대로 두고, 파일도 다시 쓰지 않습니다.
            result = export(tmp / "events", {}, out, today, "T2", None, manual_dir)
            self.assertNotIn("schedule.json", result["written"])
            doc = json.loads((out / "schedule.json").read_text(encoding="utf-8"))
            self.assertEqual(len(doc["holidays"]), 2)

            # 공휴일만 바뀌어도 다시 씁니다.
            holidays["2026"].append({"date": "2026-12-31", "name": "임시공휴일"})
            result = export(tmp / "events", {}, out, today, "T3", None, manual_dir, None, None, holidays)
            self.assertIn("schedule.json", result["written"])

    def test_real_list_file_is_valid(self):
        path = Path(__file__).parent.parent / "manual" / "anniversaries.json"
        doc, problems = load(path)
        self.assertEqual(problems, [])
        events, problems = expand(doc, date(2026, 1, 1), date(2027, 12, 31))
        self.assertEqual(problems, [])
        titles = [a["title"] for a in doc["anniversaries"]]
        self.assertGreater(len(events), 2 * len(titles) - 10)


if __name__ == "__main__":
    unittest.main()
