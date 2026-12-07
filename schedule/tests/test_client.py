import json
import unittest
import urllib.error

from collector.client import AssemblyApiError, AssemblyClient, get_all, parse_payload
from tests.helpers import payload

SECRET = "SECRET-KEY-123"


def make_client(responses):
    """responses: 호출 순서대로 돌려줄 값(bytes, dict, 또는 Exception)."""
    queue = list(responses)
    urls = []

    def opener(url, timeout):
        urls.append(url)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return json.dumps(item).encode() if isinstance(item, dict) else item

    client = AssemblyClient(SECRET, retry_waits=(0, 0), pause=0, opener=opener, sleep=lambda s: None)
    return client, urls


class ParsePayloadTest(unittest.TestCase):
    def test_normal(self):
        self.assertEqual(parse_payload("X", payload("X", [{"a": 1}])), (1, [{"a": 1}]))

    def test_no_data_is_empty_not_error(self):
        self.assertEqual(parse_payload("X", {"RESULT": {"CODE": "INFO-200"}}), (0, []))

    def test_error_code(self):
        with self.assertRaisesRegex(AssemblyApiError, "ERROR-290"):
            parse_payload("X", {"RESULT": {"CODE": "ERROR-290"}})

    def test_unexpected_shape(self):
        with self.assertRaises(AssemblyApiError):
            parse_payload("X", {"Y": []})


class ClientTest(unittest.TestCase):
    def test_retries_then_succeeds(self):
        client, urls = make_client([urllib.error.URLError("down"), b"not json", payload("X", [{"a": 1}])])
        self.assertEqual(client.get_page("X", {}), (1, [{"a": 1}]))
        self.assertEqual(len(urls), 3)

    def test_gives_up_without_leaking_key(self):
        client, _ = make_client([urllib.error.URLError(f"bad url KEY={SECRET}")] * 3)
        with self.assertRaises(AssemblyApiError) as caught:
            client.get_page("X", {"DT": "2026-12-01"})
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertIn("DT=2026-12-01", str(caught.exception))

    def test_auth_error_is_not_retried(self):
        client, urls = make_client([{"RESULT": {"CODE": "ERROR-290"}}])
        with self.assertRaises(AssemblyApiError):
            client.get_page("X", {})
        self.assertEqual(len(urls), 1)

    def test_get_all_pages(self):
        rows = [{"n": i} for i in range(5)]
        client, urls = make_client([payload("X", rows[:2], 5), payload("X", rows[2:4], 5), payload("X", rows[4:], 5)])
        self.assertEqual(get_all(client, "X", {}, size=2), rows)
        self.assertIn("pIndex=3", urls[-1])

    def test_get_all_detects_changing_total(self):
        client, _ = make_client([payload("X", [{"n": 1}], 2), payload("X", [{"n": 2}], 3)])
        with self.assertRaisesRegex(AssemblyApiError, "바뀌었습니다"):
            get_all(client, "X", {}, size=1)

    def test_get_all_detects_short_result(self):
        client, _ = make_client([payload("X", [{"n": 1}], 3), payload("X", [], 3)])
        with self.assertRaises(AssemblyApiError):
            get_all(client, "X", {}, size=1)


if __name__ == "__main__":
    unittest.main()
