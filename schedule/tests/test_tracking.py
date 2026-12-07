import unittest
from datetime import date

from collector.export import FIELDS
from collector.tracking import missing_types, track

TODAY = date(2026, 12, 7)
NOW = "2026-12-07T10:00:00+09:00"


def e(id_, type_="세미나", date_="2026-12-10", start="14:00", title="토론회", location="제1세미나실", **kw):
    base = dict.fromkeys(FIELDS, "")
    base.update(id=id_, date=date_, start_time=start, time_text=start, type=type_, title=title,
                location=location, agenda=[], attendees=[], attachments=[], related_committees=[],
                status="예정", changes=[], origin="자동")
    base.update(kw)
    return base


class TrackTest(unittest.TestCase):
    def test_first_run_untouched(self):
        events, summary = track([], [e("a")], TODAY, NOW)
        self.assertTrue(summary["first_run"])
        self.assertEqual(events[0]["added_at"], "")

    def test_time_change_on_seminar_keeps_old_id(self):
        # 세미나는 내용이 바뀌면 id가 바뀜 → 같은 날짜+제목으로 알아봄
        events, s = track([e("old")], [e("new", start="16:00")], TODAY, NOW)
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual((ev["id"], ev["status"], ev["start_time"], ev["changed_at"]), ("old", "변경", "16:00", NOW))
        self.assertEqual(ev["changes"], [{"field": "start_time", "before": "14:00", "after": "16:00", "at": NOW}])
        self.assertEqual(s["changed"], 1)

    def test_date_move_matched_by_title_and_host(self):
        events, s = track([e("old", host="A의원실")], [e("new", date_="2026-12-12", host="A의원실")], TODAY, NOW)
        self.assertEqual(events[0]["id"], "old")
        self.assertEqual(events[0]["changes"][0]["field"], "date")

    def test_fill_empty_not_change_and_title_silent(self):
        events, s = track([e("a", location="")], [e("a", location="제2세미나실")], TODAY, NOW)
        self.assertEqual((events[0]["status"], events[0]["changes"]), ("예정", []))
        events, s = track([e("a")], [e("a", location="")], TODAY, NOW)  # 값이 비워짐
        self.assertEqual(events[0]["status"], "예정")
        events, s = track([e("a")], [e("a", title="토론회 (수정)")], TODAY, NOW)
        self.assertEqual(events[0]["status"], "예정")
        self.assertEqual(events[0]["title"], "토론회 (수정)")

    def test_cancel_future_keep_past(self):
        prev = [e("future"), e("past", date_="2026-12-05", title="지난 토론회"), e("other", title="남는 것")]
        events, s = track(prev, [e("other", title="남는 것")], TODAY, NOW)
        by_id = {x["id"]: x for x in events}
        self.assertEqual(by_id["future"]["status"], "취소")
        self.assertEqual(by_id["future"]["changes"][-1]["after"], "취소")
        self.assertEqual(by_id["past"]["status"], "예정")
        self.assertEqual(s["cancelled"], 1)

    def test_no_cancel_for_party_failed_or_mass_drop(self):
        events, _ = track([e("p", type_="정당 주요일정")], [], TODAY, NOW)
        self.assertEqual(events[0]["status"], "예정")
        events, s = track([e("x", title="가"), e("y", title="나")], [e("y", title="나")], TODAY, NOW, held_types={"세미나"})
        self.assertEqual({x["id"]: x["status"] for x in events}["x"], "예정")
        prev = [e(f"m{i}", title=f"t{i}") for i in range(10)]
        events, s = track(prev, prev[:4], TODAY, NOW)  # 6/10 사라짐 → 수집 오류로 봄
        self.assertEqual(s["cancelled"], 0)
        self.assertEqual(s["held"], ["세미나"])

    def test_restore_after_cancel(self):
        cancelled = e("a", status="취소", changed_at="T0",
                      changes=[{"field": "status", "before": "예정", "after": "취소", "at": "T0"}])
        events, s = track([cancelled], [e("a")], TODAY, NOW)
        self.assertEqual(events[0]["status"], "예정")
        self.assertEqual(events[0]["changes"][-1], {"field": "status", "before": "취소", "after": "예정", "at": NOW})
        self.assertEqual(s["restored"], 1)

    def test_new_event_gets_added_at(self):
        events, s = track([e("a")], [e("a"), e("b", title="새 토론회")], TODAY, NOW)
        self.assertEqual({x["id"]: x["added_at"] for x in events}, {"a": "", "b": NOW})

    def test_same_title_briefings_pair_by_time(self):
        prev = [e("p1", type_="기자회견", title="브리핑", start="10:00"),
                e("p2", type_="기자회견", title="브리핑", start="15:00")]
        cur = [e("n1", type_="기자회견", title="브리핑", start="15:05"),
               e("n2", type_="기자회견", title="브리핑", start="10:00")]
        events, _ = track(prev, cur, TODAY, NOW)
        by_id = {x["id"]: x for x in events}
        self.assertEqual(by_id["p2"]["start_time"], "15:05")
        self.assertEqual(by_id["p1"]["status"], "예정")

    def test_missing_types(self):
        self.assertEqual(missing_types([e("a"), e("p", type_="정당 주요일정")], [], TODAY), {"세미나"})


if __name__ == "__main__":
    unittest.main()
