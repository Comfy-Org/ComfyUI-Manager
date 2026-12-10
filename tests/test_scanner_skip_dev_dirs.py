"""Scanner must not count nodes that only exist in dev-only scripts.

Regression test for #3256: the extension-node-map for ComfyUI-H3-Continuum
listed 63 nodes, including test/tool-only IDs such as P24DecodedFixture
(tools/p24_comfy_integration_probe.py), P25StoredLongTerminalFixture and
P25SyntheticDecodedStressFixture (tools/p25_gpu_acceptance_probe.py and
tests/), VAEDecodeAudio (tools/ and tests/ only) and
H3CoreContinuumGpuDiagnostic (tools/gpu_diagnostic_node/nodes.py). None of
those files ship as nodes: ComfyUI only loads what the pack's __init__
imports. The scanner's extract_nodes_from_repo walked every .py file under
the repo root, so dev-only registrations leaked into the published map and
produced phantom node counts and a false VAEDecodeAudio conflict with core.

Run with: python3 -m unittest tests.test_scanner_skip_dev_dirs -v
(pytest collects it too.)
"""
import sys
import tempfile
import types
import unittest
from pathlib import Path

# scanner.py imports GitPython and PyGithub at module scope; neither is
# needed by extract_nodes_from_repo, so stub them out.
for _name, _attrs in (
    ("git", {"Repo": object}),
    ("github", {"Github": object, "Auth": types.SimpleNamespace(Token=lambda t: None)}),
):
    _mod = types.ModuleType(_name)
    for _k, _v in _attrs.items():
        setattr(_mod, _k, _v)
    sys.modules.setdefault(_name, _mod)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scanner  # noqa: E402


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestScannerSkipsDevDirs(unittest.TestCase):
    def test_nodes_only_in_tests_and_tools_are_not_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "nodes.py", (
                "class RealNode:\n"
                "    pass\n"
                "NODE_CLASS_MAPPINGS = {\n"
                '    "RealNode": RealNode,\n'
                "}\n"
            ))
            _write(root / "tests" / "test_probe.py", (
                "class TestOnlyFixture:\n"
                "    pass\n"
                "NODE_CLASS_MAPPINGS = {\n"
                '    "TestOnlyFixture": TestOnlyFixture,\n'
                "}\n"
            ))
            _write(root / "tools" / "probe.py", (
                "class ToolOnlyProbe:\n"
                "    pass\n"
                "NODE_CLASS_MAPPINGS = {\n"
                '    "ToolOnlyProbe": ToolOnlyProbe,\n'
                "}\n"
            ))
            nodes, _metadata = scanner.extract_nodes_from_repo(root, force_rescan=True)

            self.assertIn("RealNode", nodes)
            self.assertNotIn("TestOnlyFixture", nodes)
            self.assertNotIn("ToolOnlyProbe", nodes)


if __name__ == "__main__":
    unittest.main()
