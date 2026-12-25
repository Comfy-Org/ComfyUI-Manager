"""The model list must not list the same file twice for the same place (#1843).

Two entries with the same URL, save_path and filename download the same file
to the same path, so the Model Manager shows the same model twice and the
second entry can never install anything the first one does not. Entries that
share a URL but install to a different save_path are intentional (the same
file serves two node packs), so only the full triple is a duplicate.
"""
import json
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_model_list():
    with open(REPO_ROOT / "model-list.json", encoding="utf-8") as f:
        return json.load(f)["models"]


class TestModelListNoDuplicateFiles(unittest.TestCase):
    def test_no_duplicate_model_files(self):
        models = load_model_list()
        self.assertTrue(models, "model-list.json has no models")

        seen = {}
        duplicates = []
        for model in models:
            key = (model["url"], model.get("save_path"), model.get("filename"))
            if key in seen:
                duplicates.append((seen[key]["name"], model["name"], key[0]))
            else:
                seen[key] = model

        self.assertFalse(
            duplicates,
            "model-list.json lists the same file twice for the same path: "
            + "; ".join(f"{a!r} and {b!r} share {url}" for a, b, url in duplicates),
        )

    def test_model_entries_have_a_download_url(self):
        for model in load_model_list():
            self.assertTrue(model.get("url"), f"model entry without url: {model.get('name')}")


if __name__ == "__main__":
    unittest.main()
