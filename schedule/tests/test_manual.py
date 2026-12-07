import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from collector import manual
from collector.export import FIELDS, export
from collector.tracking import track

TODAY = date(2026, 12, 7)


def e(id_, **kw):
    base = dict.fromkeys(FIELDS, "")
    base.update(id=id_, date="2026-12-10", start_time="14:00", time_text="14:00", type="세미나", title="토론회",
                location="A실", agenda=[], attendees=[], attachments=[], related_committees=[],
                status="예정", changes=[], origin="자동")
    base.update(kw)
    return base


class ValidateTest(unittest.TestCase):
    def test_good(self):
        doc = {"edits": [{"id": "a", "set": {"location": "B실"}, "memo": "x"}, {"id": "b", "hide": True}],
               "added": [{"key": "k1", "date": "2026-12-10", "type": "기자회견", "title": "간담회", "start_time": "10:00"}]}
        self.assertEqual(manual.validate(doc), [])

    def test_bad(self):
        doc = {"edits": [{"id": "a", "set": {"id": "x", "start_time": "2시", "status": "예정"}}, {"hide": True}],
               "added": [{"key": "k", "type": "없는종류"}, {"key": "k", "date": "2026-12-10", "type": "세미나", "title": "t"}]}
        problems = "\n".join(manual.validate(doc))
        for word in ['"id"는 고칠 수 없는', '"start_time"는 "14:00"', '"status"는 "취소"만', '"id"가 없습니다',
                     '"date"가 없습니다', '"type"은', "겹칩니다"]:
            self.assertIn(word, problems)

    def test_load_falls_back_to_last_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "edits.json"
            state = {}
            path.write_text('{"edits": [{"id": "a", "hide": true}], "added": []}', encoding="utf-8")
            edits, problems = manual.load(path, state)
            self.assertEqual((problems, manual.hidden_ids(edits)), ([], {"a"}))
            path.write_text('{"edits": [{"id": "a", "hide": true},], "added": []}', encoding="utf-8")  # 쉼표 오류
            edits, problems = manual.load(path, state)
            self.assertIn("JSON 형식 오류", problems[0])
            self.assertEqual(manual.hidden_ids(edits), {"a"})
            self.assertEqual(len(manual.format_alert(problems, state)), 1)
            self.assertEqual(manual.format_alert(problems, state), [])  # 같은 오류는 한 번만


class ApplyTest(unittest.TestCase):
    def test_admin_value_kept_until_assembly_changes(self):
        state = {}
        edits = {"edits": [{"id": "a", "set": {"location": "관리자실"}}], "added": []}
        out, alerts = manual.apply([e("a", location="A실")], edits, state)
        self.assertEqual((out[0]["location"], alerts), ("관리자실", []))
        out, alerts = manual.apply([e("a", location="A실")], edits, state)  # 국회 값 그대로
        self.assertEqual(out[0]["location"], "관리자실")
        out, alerts = manual.apply([e("a", location="B실")], edits, state)  # 국회가 새로 바꿈
        self.assertEqual(out[0]["location"], "B실")
        self.assertEqual(len(alerts), 1)
        self.assertIn("관리자실", alerts[0]["body"])
        out, alerts = manual.apply([e("a", location="B실")], edits, state)  # 같은 알림은 반복하지 않음
        self.assertEqual(alerts, [])

    def test_assembly_catches_up_no_alert(self):
        state = {}
        edits = {"edits": [{"id": "a", "set": {"location": "관리자실"}}], "added": []}
        manual.apply([e("a", location="A실")], edits, state)
        out, alerts = manual.apply([e("a", location="관리자실")], edits, state)
        self.assertEqual((out[0]["location"], alerts), ("관리자실", []))

    def test_added_event(self):
        edits = {"edits": [], "added": [{"key": "k1", "date": "2026-12-10", "type": "기자회견", "title": "간담회",
                                          "start_time": "10:00", "memo": "m"}]}
        out, _ = manual.apply([], edits, {})
        ev = out[0]
        self.assertEqual(list(ev), FIELDS)
        self.assertEqual((ev["origin"], ev["time_text"], ev["status"]), ("직접", "10:00", "예정"))
        self.assertTrue(ev["id"].startswith("manual-"))

    def test_id_list(self):
        self.assertEqual(manual.id_list_csv([e("a")]).splitlines()[1], "2026-12-10,14:00,세미나,토론회,a")


class WithTrackingTest(unittest.TestCase):
    def test_admin_change_marked_once_and_cancel(self):
        state = {}
        edits = {"edits": [{"id": "a", "set": {"start_time": "16:00"}}], "added": []}
        cur, _ = manual.apply([e("a")], edits, state)
        events, _ = track([e("a")], cur, TODAY, "T1")
        self.assertEqual((events[0]["status"], len(events[0]["changes"])), ("변경", 1))
        cur, _ = manual.apply([e("a")], edits, state)
        events2, _ = track(events, cur, TODAY, "T2")
        self.assertEqual(len(events2[0]["changes"]), 1)  # 다음 갱신 때 반복 기록 안 함
        edits = {"edits": [{"id": "a", "set": {"start_time": "16:00", "status": "취소"}}], "added": []}
        cur, _ = manual.apply([e("a")], edits, state)
        events3, _ = track(events2, cur, TODAY, "T3")
        self.assertEqual(events3[0]["status"], "취소")
        cur, _ = manual.apply([e("a")], edits, state)
        events4, _ = track(events3, cur, TODAY, "T4")
        self.assertEqual(len(events4[0]["changes"]), len(events3[0]["changes"]))

    def test_removed_added_event_disappears(self):
        added = manual._added_event({"key": "k", "date": "2026-12-10", "type": "세미나", "title": "직접"})
        events, s = track([added], [], TODAY, "T")
        self.assertEqual((events, s["cancelled"]), ([], 0))


class ExportManualTest(unittest.TestCase):
    def test_hide_and_title_edit_on_seminar(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "events").mkdir()
            manual_dir = tmp / "manual"
            manual_dir.mkdir()
            raw = [{"id": "s1", "source": "seminar", "kind": "세미나", "date": "2026-12-10", "start_time": "14:00",
                    "end_time": None, "time_text": "14:00", "title": "원래 제목", "committee": "", "location": "A실",
                    "host": "", "description": "", "url": "", "ref": None, "extra": {}},
                   {"id": "s2", "source": "seminar", "kind": "세미나", "date": "2026-12-11", "start_time": "10:00",
                    "end_time": None, "time_text": "10:00", "title": "숨길 것", "committee": "", "location": "",
                    "host": "", "description": "", "url": "", "ref": None, "extra": {}}]
            (tmp / "events" / "2026-12.json").write_text(json.dumps({"events": raw}), encoding="utf-8")
            out = tmp / "out"
            export(tmp / "events", {}, out, TODAY, "T0", None, manual_dir)
            (manual_dir / "edits.json").write_text(json.dumps({"edits": [
                {"id": "s1", "set": {"title": "고친 제목"}}, {"id": "s2", "hide": True}]}), encoding="utf-8")
            export(tmp / "events", {}, out, TODAY, "T1", None, manual_dir)
            # 세미나는 내용이 바뀌면 id가 바뀌므로, 국회 쪽 행이 바뀐 상황을 흉내 냄
            raw[0]["id"] = "s1-new"
            (tmp / "events" / "2026-12.json").write_text(json.dumps({"events": raw}), encoding="utf-8")
            export(tmp / "events", {}, out, TODAY, "T2", None, manual_dir)
            events = json.loads((out / "schedule.json").read_text(encoding="utf-8"))["events"]
            self.assertEqual([(x["id"], x["title"], x["status"]) for x in events], [("s1", "고친 제목", "예정")])
            self.assertIn("s1", (manual_dir / "id-list.csv").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
