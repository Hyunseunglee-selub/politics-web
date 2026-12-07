import unittest

from collector.normalize import normalize
from collector.sources import SOURCES
from tests.helpers import sample


class NormalizeTest(unittest.TestCase):
    def test_every_source_has_a_sample(self):
        for source in SOURCES:
            event = normalize(source.id, sample(source.id))
            self.assertEqual(event["source"], source.id)
            self.assertRegex(event["date"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertTrue(event["title"], source.id)
            self.assertEqual(len(event["id"]), 16)

    def test_plenary(self):
        e = normalize("plenary", sample("plenary"))
        self.assertEqual((e["kind"], e["date"], e["start_time"]), ("본회의", "2026-11-19", "14:00"))
        self.assertEqual(e["ref"], "plenary:8821")
        self.assertEqual(e["description"], "1. 법률안\n2. 동의안")
        self.assertEqual(e["extra"]["session"], "제439회국회(정기회)")

    def test_committee_meeting_type_from_link(self):
        e = normalize("committee", sample("committee"))
        self.assertEqual(e["ref"], "committee:agri.na.go.kr:10121625")
        self.assertEqual((e["extra"]["meeting_type"], e["extra"]["meeting_type_code"]), ("소위원회", "002"))

        for code, expected in (("001", "전체회의"), ("004", "공청회"), ("008", "국정조사"), ("999", "기타")):
            row = sample("committee")
            row["LINK_URL2"] = row["LINK_URL2"].replace("cmtCnclDivCd=002", f"cmtCnclDivCd={code}")
            self.assertEqual(normalize("committee", row)["extra"]["meeting_type"], expected)

    def test_committee_unknown_or_missing_type(self):
        row = sample("committee")
        row["LINK_URL2"] = row["LINK_URL2"].replace("cmtCnclDivCd=002", "cmtCnclDivCd=123")
        extra = normalize("committee", row)["extra"]
        self.assertNotIn("meeting_type", extra)  # 모르는 코드는 추측하지 않음
        self.assertEqual(extra["meeting_type_code"], "123")
        extra = normalize("committee", sample("committee_time_text"))["extra"]  # 링크에 코드 없음
        self.assertNotIn("meeting_type", extra)

    def test_committee_text_time_is_kept(self):
        e = normalize("committee", sample("committee_time_text"))
        self.assertIsNone(e["start_time"])
        self.assertEqual(e["time_text"], "본회의 산회 직후")
        self.assertEqual(e["committee"], "정무위원회")
        self.assertEqual(e["description"], "")

    def test_speaker_location_split(self):
        e = normalize("speaker", sample("speaker"))
        self.assertEqual((e["title"], e["location"]), ("김종철 신임 경찰청장 예방", "의장집무실"))

    def test_seminar(self):
        e = normalize("seminar", sample("seminar"))
        self.assertEqual((e["start_time"], e["end_time"]), ("14:00", "17:00"))
        self.assertEqual(e["host"], "한지아 의원실, 대한민국의학한림원")
        self.assertTrue(e["extra"]["image_url"].startswith("https://"))

    def test_old_seminar_date_with_dots(self):
        e = normalize("seminar", sample("seminar_old"))
        self.assertEqual(e["date"], "2007-01-12")
        self.assertEqual(e["location"], "")
        self.assertIsNone(e["ref"])

    def test_notices_keep_attachments_and_clean_body(self):
        e = normalize("agenda_notice", sample("agenda_notice"))
        self.assertEqual(e["description"], "※ 제 439 회국회 ( 정기회 ) 회기 전체 의사일정입니다 .")
        self.assertEqual(len(e["extra"]["attachments"]), 2)
        e = normalize("political_schedule", sample("political_schedule"))
        self.assertEqual(e["description"], "12월 3일(목) 주요정치일정입니다.")
        self.assertEqual(e["extra"]["notice_type"], "국회공지")

    def test_all_schedule_kind(self):
        e = normalize("all_schedule", sample("all_schedule"))
        self.assertEqual(e["kind"], "국회행사")
        self.assertEqual((e["start_time"], e["end_time"]), ("15:00", "17:20"))
        self.assertEqual(e["host"], "이주희 의원실")
        self.assertNotIn("session", e["extra"])  # 빈 값은 extra에 넣지 않음

    def test_bad_date_raises(self):
        row = sample("speaker") | {"SCHEDULEDATE": "미정"}
        with self.assertRaises(ValueError):
            normalize("speaker", row)

    def test_unsafe_url_dropped(self):
        row = sample("seminar") | {"LINK": "javascript:alert(1)"}
        self.assertEqual(normalize("seminar", row)["url"], "")


if __name__ == "__main__":
    unittest.main()
