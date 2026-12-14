"""The Nunchaku pack must point at its live repo, not a renamed org (#2970).

The pack moved from nunchaku-tech to nunchaku-ai and then to nunchux-ai.
The database still referenced the nunchaku-tech URL, so the Manager showed
the pack under a dead org and could not pick up new releases (stuck at
1.0.1 while 1.2.1 is current). The live repo is nunchux-ai/ComfyUI-nunchaku,
verified against the GitHub API, which redirects the old URL there.
"""
import json
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

OLD_URL = "https://github.com/nunchaku-tech/ComfyUI-nunchaku"
NEW_URL = "https://github.com/nunchux-ai/ComfyUI-nunchaku"

# Every shipped database file that names the pack by URL.
FILES_WITH_URL_KEY = [
    "extension-node-map.json",
    "node_db/new/extension-node-map.json",
    "github-stats.json",
]


class TestNunchakuReference(unittest.TestCase):
    def test_no_stale_nunchaku_tech_url(self):
        files = ["custom-node-list.json"] + FILES_WITH_URL_KEY
        for name in files:
            text = (REPO_ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn(
                "nunchaku-tech", text, f"{name} still references the renamed org nunchaku-tech"
            )

    def test_nunchaku_points_at_live_repo(self):
        with open(REPO_ROOT / "custom-node-list.json", encoding="utf-8") as f:
            nodes = json.load(f)["custom_nodes"]
        entry = next(n for n in nodes if n["title"] == "ComfyUI-nunchaku")
        self.assertEqual(entry["reference"], NEW_URL)
        self.assertEqual(entry["files"], [NEW_URL])

        for name in FILES_WITH_URL_KEY:
            with open(REPO_ROOT / name, encoding="utf-8") as f:
                data = json.load(f)
            self.assertIn(NEW_URL, data, f"{name} has no entry for {NEW_URL}")


if __name__ == "__main__":
    unittest.main()
