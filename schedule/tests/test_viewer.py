import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from collector.viewer import make_server


class ViewerServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data = root / "data"
        (self.data / "events").mkdir(parents=True)
        (self.data / "events" / "index.json").write_text(json.dumps({"months": {"2026-12": 1}}), encoding="utf-8")
        self.viewer = root / "viewer"
        self.viewer.mkdir()
        (self.viewer / "index.html").write_text("<p>viewer</p>", encoding="utf-8")
        (root / "secret.txt").write_text("secret", encoding="utf-8")
        self.server = make_server(self.data, 0, viewer_dir=self.viewer)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get(self, path):
        with urllib.request.urlopen(self.base + path) as res:
            return res.status, res.read().decode("utf-8")

    def test_serves_page_and_data(self):
        self.assertIn("viewer", self.get("/")[1])
        self.assertEqual(json.loads(self.get("/data/events/index.json")[1])["months"], {"2026-12": 1})

    def test_cannot_escape_folders(self):
        for path in ("/../secret.txt", "/data/../../secret.txt", "/%2e%2e/secret.txt"):
            with self.assertRaises(urllib.error.HTTPError, msg=path):
                self.get(path)

    def test_only_listens_locally(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
