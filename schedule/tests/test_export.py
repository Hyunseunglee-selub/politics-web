import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from collector.export import FIELDS, agenda_lines, convert, export, failed_sources, sort_key


def ev(source, kind, **kw):
    base = {"id": kw.pop("id", f"{source}-{kind}"), "source": source, "kind": kind, "date": "2026-12-08",
            "start_time": None, "end_time": None, "time_text": "", "title": "제목", "committee": "",
            "location": "", "host": "", "description": "", "url": "", "ref": None, "extra": {}}
    base.update(kw)
    return base


class ConvertTest(unittest.TestCase):
    def test_types_and_skips(self):
        self.assertEqual(convert(ev("plenary", "본회의"))["type"], "본회의")
        self.assertEqual(convert(ev("speaker", "의장단(국회의장)"))["type"], "국회의장")
        self.assertEqual(convert(ev("all_schedule", "기자회견"))["type"], "기자회견")
        self.assertEqual(convert(ev("all_schedule", "의장단(부의장)"))["type"], "국회부의장")
        self.assertEqual(convert(ev("seminar", "세미나"))["type"], "세미나")
        # 통합 API의 본회의·위원회·국회행사는 다른 API와 중복이라 내보내지 않음
        for kind in ("본회의", "위원회", "국회행사", "의장단(국회의장)"):
            self.assertIsNone(convert(ev("all_schedule", kind)))
        self.assertIsNone(convert(ev("agenda_notice", "의사일정공지")))
        self.assertIsNone(convert(ev("political_schedule", "주요정치일정")))

    def test_all_fields_present_and_no_null(self):
        out = convert(ev("committee", "위원회", start_time="10:00", extra={"meeting_type": "소위원회"}))
        self.assertEqual(list(out), FIELDS)
        self.assertNotIn(None, out.values())
        self.assertEqual(out["end_time"], "")
        self.assertEqual(out["subtype"], "소위원회")

    def test_committee_names(self):
        def c(committee, title="전체회의"):
            out = convert(ev("committee", "위원회", committee=committee, title=title))
            return out["committee"], out["special_committee"]
        self.assertEqual(c("법제사법위원회"), ("법제사법위원회", ""))
        self.assertEqual(c("예산결산특별위원회"), ("예산결산특별위원회", ""))
        self.assertEqual(c("기후에너지환경노동위원회", "전체회의(기후위기 특별위원회)"), ("특별위원회", "기후위기 특별위원회"))
        self.assertEqual(c("특별위원회"), ("특별위원회", ""))
        self.assertEqual(c("연금개혁 특별위원회"), ("특별위원회", "연금개혁 특별위원회"))

    def test_vice_speaker_location_split(self):
        out = convert(ev("all_schedule", "의장단(부의장)", title="예산안 시정연설 / 국회 본회의장"))
        self.assertEqual((out["title"], out["location"]), ("예산안 시정연설", "국회 본회의장"))

    def test_middot_and_poster(self):
        out = convert(ev("seminar", "세미나", title="연기middot;공주", extra={"image_url": "https://x/p.png"}))
        self.assertEqual(out["title"], "연기·공주")
        self.assertEqual(out["attachments"], ["https://x/p.png"])
        self.assertEqual(out["agenda"], [])

    def test_agenda_lines(self):
        text = "1. [2220338] 가법 일부개정법률안\n2. 나법middot;다법\n※ 사정에 따라 변경될 수 있음"
        self.assertEqual(agenda_lines(text), ["[2220338] 가법 일부개정법률안", "나법·다법"])


class SortTest(unittest.TestCase):
    def test_order(self):
        items = [convert(e) for e in [
            ev("seminar", "세미나", id="a", start_time="10:00", title="가"),
            ev("plenary", "본회의", id="b", start_time="10:00"),
            ev("speaker", "의장단(국회의장)", id="c"),
            ev("committee", "위원회", id="d", start_time="09:00"),
        ]]
        self.assertEqual([e["id"] for e in sorted(items, key=sort_key)], ["d", "b", "a", "c"])


class ExportTest(unittest.TestCase):
    def test_split_and_write_only_when_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "events").mkdir()
            rows = [ev("plenary", "본회의", id="old", date="2026-10-01"),
                    ev("plenary", "본회의", id="recent", date="2026-12-01"),
                    ev("plenary", "본회의", id="future", date="2026-12-20")]
            (tmp / "events" / "2026-12.json").write_text(json.dumps({"events": rows}), encoding="utf-8")
            out = tmp / "out"
            r1 = export(tmp / "events", {}, out, date(2026, 12, 7), "T1")
            current = json.loads((out / "schedule.json").read_text(encoding="utf-8"))
            self.assertEqual([e["id"] for e in current["events"]], ["recent", "future"])
            self.assertEqual(current["failed_sources"], [])
            self.assertEqual(sorted(p.name for p in (out / "schedule-archive").iterdir()), ["2026-10.json", "2026-12.json"])
            self.assertIn("schedule.json", r1["written"])
            r2 = export(tmp / "events", {}, out, date(2026, 12, 7), "T2")
            self.assertEqual(r2["written"], [])
            self.assertEqual(json.loads((out / "schedule.json").read_text(encoding="utf-8"))["updated_at"], "T1")

    def test_failed_sources(self):
        status = {"last_run": {"failed_sources": ["all_schedule"]},
                  "sources": {"all_schedule": {"last_success": "2026-12-07T09:10:00+09:00"}}}
        self.assertEqual(failed_sources(status), [
            {"type": "국회부의장", "last_success": "2026-12-07T09:10:00+09:00"},
            {"type": "기자회견", "last_success": "2026-12-07T09:10:00+09:00"},
        ])


if __name__ == "__main__":
    unittest.main()
