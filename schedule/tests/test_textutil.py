import unittest

from collector.textutil import clean_line, clean_text, parse_date, parse_time


class ParseDateTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(parse_date("2026-12-03"), "2026-12-03")
        self.assertEqual(parse_date("2007.01.12"), "2007-01-12")
        self.assertEqual(parse_date("20261203"), "2026-12-03")
        self.assertEqual(parse_date(" 2026-1-5 "), "2026-01-05")

    def test_invalid(self):
        for value in (None, "", "미정", "2026-13-01", "2026-02-30", 20261203):
            self.assertIsNone(parse_date(value), value)


class ParseTimeTest(unittest.TestCase):
    def test_clock(self):
        self.assertEqual(parse_time("14:00"), ("14:00", None))
        self.assertEqual(parse_time("9:30"), ("09:30", None))
        self.assertEqual(parse_time("14:00~17:00"), ("14:00", "17:00"))
        self.assertEqual(parse_time("15:00 ~ 17:20"), ("15:00", "17:20"))

    def test_text_is_not_guessed(self):
        self.assertEqual(parse_time("본회의 산회 직후"), (None, None))
        self.assertEqual(parse_time(""), (None, None))
        self.assertEqual(parse_time(None), (None, None))


class CleanTextTest(unittest.TestCase):
    def test_double_escaped_html(self):
        raw = "&lt;p&gt;첫 줄&lt;/p&gt;&lt;p&gt;둘째&amp;nbsp;줄&lt;/p&gt;"
        self.assertEqual(clean_text(raw), "첫 줄\n둘째 줄")

    def test_removes_editor_comment(self):
        raw = "&lt;!--[data-hwpjson]{&quot;a&quot;: 1}--&gt;&lt;p&gt;본문&lt;/p&gt;"
        self.assertEqual(clean_text(raw), "본문")

    def test_br_and_none(self):
        self.assertEqual(clean_text("1. 법안심사<br>2. 기타<br>"), "1. 법안심사\n2. 기타")
        self.assertEqual(clean_text(None), "")
        self.assertEqual(clean_line("a<br>b"), "a b")


if __name__ == "__main__":
    unittest.main()
