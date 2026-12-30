"""Installed packs carry the folder creation time as `installed_at`.

Issue #1788 asks for an installed date next to the existing updated date,
and #842 asks for the same column so recently installed packs can be found
and uninstalled. The date comes from the installed folder itself: its
creation time on Windows, its metadata change time elsewhere.
"""
import os
import unittest
from pathlib import Path

from js_lift import NODE, TEXT_OF_HTML, JsSource, run_node
from test_install_flags_config import _run_child

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_DIR = Path(os.environ.get("MANAGER_JS_DIR") or (REPO_ROOT / "js"))
JS = JsSource(JS_DIR)
CUSTOM_NODES_SRC = (JS_DIR / "custom-nodes-manager.js").read_text(encoding="utf-8")

PRELUDE = '''
import asyncio, pathlib
import cnr_utils
core = manager_core
nodes = pathlib.Path(tmp) / 'custom_nodes'
nodes.mkdir()
sys.modules['folder_paths'].get_folder_paths = lambda name: [str(nodes)]
core.get_default_custom_nodes_path = lambda: str(nodes)
config = {'network_mode': 'public', 'channel_url': core.DEFAULT_CHANNEL, 'http_channel_enabled': False,
          'allow_flagged_nodepack_install': False}
core.get_config = lambda: config
core.valid_channels.add(core.DEFAULT_CHANNEL)
FOO_URL = 'https://github.com/example/ComfyUI-Foo'
BAZ_URL = 'https://github.com/example/comfyui-baz'
REGISTRY = [
    {'id': 'comfyui-foo', 'name': 'Foo', 'repository': FOO_URL, 'publisher': {'name': 'example'},
     'description': '', 'latest_version': {'version': '1.0.1'}},
    {'id': 'comfyui-baz', 'name': 'Baz', 'repository': BAZ_URL, 'publisher': {'name': 'example'},
     'description': '', 'latest_version': {'version': '2.0.0'}},
]
NODE_LIST = [
    {'author': 'example', 'title': 'ComfyUI-Foo', 'reference': FOO_URL, 'files': [FOO_URL],
     'install_type': 'git-clone', 'description': ''},
    {'author': 'example', 'title': 'ComfyUI-Bar', 'reference': 'https://github.com/example/ComfyUI-Bar',
     'files': ['https://github.com/example/ComfyUI-Bar'], 'install_type': 'git-clone', 'description': ''},
]

async def get_cnr_data(*args, **kwargs):
    return REGISTRY

async def get_data_by_mode(mode, filename, channel_url=None):
    return {'custom_nodes': [dict(item) for item in NODE_LIST]}

cnr_utils.get_cnr_data = get_cnr_data
core.get_data_by_mode = get_data_by_mode
manager = core.UnifiedManager()
core.unified_manager = manager

def pack(path, project_name, version):
    path.mkdir(parents=True)
    (path / '__init__.py').write_text('NODE_CLASS_MAPPINGS = {}\\n')
    (path / 'pyproject.toml').write_text(f'[project]\\nname = "{project_name}"\\nversion = "{version}"\\n')
    (path / '.tracking').write_text('__init__.py\\npyproject.toml\\n')
    return path

def stamp(path):
    return core.datetime.fromtimestamp(os.stat(path).st_ctime, tz=core.timezone.utc).astimezone().isoformat(timespec='seconds')

def emit(value):
    print()
    print(json.dumps(value))
'''


def run(body):
    return _run_child(PRELUDE + body)


class InstalledAtRowTest(unittest.TestCase):
    def test_installed_rows_carry_the_folder_date(self):
        data = run('''
foo = pack(nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1')
baz = pack(nodes / '.disabled' / 'comfyui-baz', 'comfyui-baz', '2.0.0')
asyncio.run(manager.reload('cache'))
rows = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))
emit({
    'foo_state': rows['ComfyUI-Foo']['state'],
    'foo_at': rows['ComfyUI-Foo'].get('installed_at'),
    'foo_stamp': stamp(foo),
    'baz_state': rows['comfyui-baz']['state'],
    'baz_at': rows['comfyui-baz'].get('installed_at'),
    'baz_stamp': stamp(baz),
    'bar_state': rows['ComfyUI-Bar']['state'],
    'bar_at': rows['ComfyUI-Bar'].get('installed_at'),
})
''')
        self.assertEqual(data['foo_state'], 'enabled')
        self.assertEqual(data['foo_at'], data['foo_stamp'])
        self.assertEqual(data['baz_state'], 'disabled')
        self.assertEqual(data['baz_at'], data['baz_stamp'])
        self.assertEqual(data['bar_state'], 'not-installed')
        self.assertIsNone(data['bar_at'])
        self.assertIn('T', data['foo_at'])
        self.assertTrue(data['foo_at'][-6] == '+' or data['foo_at'][-6] == '-', data['foo_at'])


def _lift_installed_formatter() -> str:
    start = CUSTOM_NODES_SRC.index("id: 'installed_at',")
    end = CUSTOM_NODES_SRC.index("\n\t\t}", start)
    block = CUSTOM_NODES_SRC[start:end]
    marker = "formatter:"
    return block[block.index(marker) + len(marker):].strip()


@unittest.skipIf(NODE is None, "node is required to execute the lifted production JS")
class InstalledAtColumnTest(unittest.TestCase):
    def test_column_formatter(self):
        script = "\n".join([
            TEXT_OF_HTML,
            JS.lift_declaration("common.js", "export function sanitizeHTML(").replace("export ", ""),
            JS.lift_span("common.js", "export function getTimeAgo(", "'in a year', diff < 0);").replace("export ", "", 1) + "\n}",
            "const fmt = %s;" % _lift_installed_formatter(),
            "console.log(JSON.stringify([fmt('2025-05-03T10:00:00+02:00'), fmt(undefined), fmt(''), fmt(-1)]));",
        ])
        values = run_node(script)
        self.assertIn(">2025-05-03</span>", values[0])
        self.assertIn("</span>", values[0])
        self.assertEqual(values[1:], ['N/A', 'N/A', 'N/A'])
