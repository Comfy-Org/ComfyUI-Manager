"""Installed packs carry the folder creation time as `installed_at`.

Issue #1788 asks for an installed date next to the existing updated date,
and #842 asks for the same column so recently installed packs can be found
and uninstalled. The date comes from the installed folder itself: its
creation time when the filesystem exposes it, or no date otherwise.
"""
import os
import unittest
from datetime import datetime
from pathlib import Path

from js_lift import NODE, TEXT_OF_HTML, JsSource, run_node
from test_install_flags_config import _run_child

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_DIR = Path(os.environ.get("MANAGER_JS_DIR") or (REPO_ROOT / "js"))
JS = JsSource(JS_DIR)
CUSTOM_NODES_SRC = (JS_DIR / "custom-nodes-manager.js").read_text(encoding="utf-8")

PRELUDE = '''
import asyncio, pathlib, time, subprocess
from unittest import mock
from types import SimpleNamespace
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
    info = os.stat(path)
    birth = getattr(info, 'st_birthtime', None)
    if birth is None and sys.platform == 'win32' and sys.version_info < (3, 12):
        # Legacy Windows Python reports creation, not metadata change, as ctime.
        birth = info.st_ctime
    elif birth is None and sys.platform.startswith('linux'):
        try:
            # Independent coreutils birth-time probe; zero means unavailable.
            birth = int(subprocess.check_output(['stat', '-Lc', '%W', '--', str(path)], text=True).strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            birth = None
    if birth is None or birth <= 0:
        return None
    return core.datetime.fromtimestamp(birth, tz=core.timezone.utc).astimezone().isoformat(timespec='seconds')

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
        if data['foo_at'] is not None:
            self.assertIn('T', data['foo_at'])
            self.assertIn(data['foo_at'][-6], '+-')

    def test_installed_date_survives_file_change_and_disable_enable(self):
        data = run('''
foo = pack(nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1')
(nodes / '.disabled').mkdir()
asyncio.run(manager.reload('cache'))
first = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))['ComfyUI-Foo'].get('installed_at')
birth = stamp(foo)
ctime = os.stat(foo).st_ctime_ns
time.sleep(1.05)
(foo / 'new.py').write_text('# created by update')
changed_ctime = os.stat(foo).st_ctime_ns
updated = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))['ComfyUI-Foo'].get('installed_at')
disabled = manager.unified_disable('comfyui-foo', False).result
after_disable = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))['ComfyUI-Foo'].get('installed_at')
enabled = manager.unified_enable('comfyui-foo', '1.0.1').result
after_enable = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))['ComfyUI-Foo'].get('installed_at')
emit({'birth': birth, 'first': first, 'updated': updated, 'after_disable': after_disable,
      'after_enable': after_enable, 'disabled': disabled, 'enabled': enabled, 'ctime_changed': changed_ctime != ctime,
      'platform': sys.platform})
''')
        self.assertTrue(data['disabled'])
        self.assertTrue(data['enabled'])
        if data['birth'] is None:
            self.skipTest('no folder birth time on this filesystem')
        if data['platform'] != 'win32':
            self.assertTrue(data['ctime_changed'])
        for field in ('first', 'updated', 'after_disable', 'after_enable'):
            self.assertEqual(data[field], data['birth'], field)

    @unittest.skipIf(os.name == 'nt', 'uses the native non-Windows manager git-pull path')
    def test_installed_date_survives_manager_git_update(self):
        data = run('''
source = pathlib.Path(tmp) / 'source'
source.mkdir()
repo = core.git.Repo.init(source)
with repo.config_writer() as config:
    config.set_value('user', 'name', 'Test')
    config.set_value('user', 'email', 'test@example.invalid')
(source / '__init__.py').write_text('NODE_CLASS_MAPPINGS = {}')
repo.index.add(['__init__.py'])
repo.index.commit('initial')
folder = nodes / 'clone'
cloned = core.git.Repo.clone_from(str(source), folder)
cloned.close()
first = core.installed_at_of(folder)
birth = stamp(folder)
ctime = os.stat(folder).st_ctime_ns
time.sleep(1.05)
(source / 'new.py').write_text('# created by update')
repo.index.add(['new.py'])
repo.index.commit('add file')
repo.close()
result = manager.repo_update(str(folder), return_postinstall=True, instant_execution=True)
second = core.installed_at_of(folder)
emit({'first': first, 'birth': birth, 'after_update': second, 'success': result.result,
      'new_file': (folder / 'new.py').is_file(), 'ctime_changed': os.stat(folder).st_ctime_ns != ctime})
''')
        self.assertTrue(data['success'])
        self.assertTrue(data['new_file'])
        self.assertTrue(data['ctime_changed'])
        self.assertEqual(data['first'], data['birth'])
        self.assertEqual(data['after_update'], data['birth'])

    def test_native_birth_time_and_unavailable_linux_birth(self):
        data = run('''
with mock.patch.object(core.os, 'stat', return_value=SimpleNamespace(st_birthtime=100, st_ctime=200)):
    native = core.installed_at_of('pack')
with mock.patch.object(core.os, 'stat', return_value=SimpleNamespace(st_ctime=200)), \
     mock.patch.object(core.platform, 'system', return_value='Linux'), \
     mock.patch.object(core.subprocess, 'check_output', return_value='0\\n'):
    unknown = core.installed_at_of('pack')
with mock.patch.object(core.os, 'stat', return_value=SimpleNamespace(st_ctime=200)), \
     mock.patch.object(core.platform, 'system', return_value='Linux'), \
     mock.patch.object(core.subprocess, 'check_output', side_effect=FileNotFoundError):
    unavailable = core.installed_at_of('pack')
with mock.patch.object(core.os, 'stat', return_value=SimpleNamespace(st_ctime=200)), \
     mock.patch.object(core.platform, 'system', return_value='Linux'), \
     mock.patch.object(core.subprocess, 'check_output', side_effect=subprocess.TimeoutExpired('stat', 1)):
    timed_out = core.installed_at_of('pack')
with mock.patch.object(core.os, 'stat', return_value=SimpleNamespace(st_ctime=200)), \
     mock.patch.object(core.platform, 'system', return_value='Linux'), \
     mock.patch.object(core.subprocess, 'check_output', return_value='100') as probe:
    linux = core.installed_at_of('-pack')
    safe_args = probe.call_args is not None and probe.call_args.args[0][-2:] == ['--', '-pack']
    safe_timeout = probe.call_args is not None and probe.call_args.kwargs.get('timeout') == 1
    shell = probe.call_args is not None and probe.call_args.kwargs.get('shell', False)
with mock.patch.object(core.os, 'stat', return_value=SimpleNamespace(st_ctime=100)), \
     mock.patch.object(core.platform, 'system', return_value='Windows'), \
     mock.patch.object(core.sys, 'version_info', (3, 11)):
    old_windows = core.installed_at_of('pack')
with mock.patch.object(core.os, 'stat', return_value=SimpleNamespace(st_ctime=100)), \
     mock.patch.object(core.platform, 'system', return_value='Windows'), \
     mock.patch.object(core.sys, 'version_info', (3, 12)):
    new_windows_without_birth = core.installed_at_of('pack')
expected = core.datetime.fromtimestamp(100, tz=core.timezone.utc).astimezone().isoformat(timespec='seconds')
emit({'native': native, 'expected': expected, 'unknown': unknown, 'unavailable': unavailable,
      'timed_out': timed_out, 'linux': linux, 'safe_args': safe_args, 'safe_timeout': safe_timeout, 'shell': shell,
      'old_windows': old_windows, 'new_windows_without_birth': new_windows_without_birth})
''')
        self.assertEqual(data['native'], data['expected'])
        self.assertIsNone(data['unknown'])
        self.assertIsNone(data['unavailable'])
        self.assertIsNone(data['timed_out'])
        self.assertEqual(data['linux'], data['expected'])
        self.assertTrue(data['safe_args'])
        self.assertTrue(data['safe_timeout'])
        self.assertFalse(data['shell'])
        self.assertEqual(data['old_windows'], data['expected'])
        self.assertIsNone(data['new_windows_without_birth'])

    def test_listing_probes_birthtimes_off_event_loop(self):
        data = run('''
import threading
REGISTRY.clear()
NODE_LIST.clear()
for i in range(12):
    node_id = f'comfyui-probe-{i}'
    REGISTRY.append({'id': node_id, 'name': node_id, 'repository': f'https://github.com/example/{node_id}',
        'publisher': {'name':'example'}, 'description':'', 'latest_version':{'version':'1.0.0'}})
    pack(nodes / node_id, node_id, '1.0.0')
expected = {node['id']: stamp(nodes / node['id']) for node in REGISTRY}
async def check():
    loop = asyncio.get_running_loop()
    caller = threading.get_ident()
    actual = core.installed_at_of
    events = []
    probes = []
    heartbeat = threading.Event()
    folder_threads = []
    worker_threads = set()
    actual_folders = manager.installed_folders_of
    def tick():
        events.append(len(probes))
        heartbeat.set()
    def tracked(path):
        worker_threads.add(threading.get_ident())
        if not probes:
            loop.call_soon_threadsafe(tick)
            # In a worker, wait for the real event-loop callback. On the
            # broken inline path do not block artificially; assertions fail.
            if threading.get_ident() != caller:
                assert heartbeat.wait(2), 'event loop did not run during birth-time collection'
        probes.append(path)
        return actual(path)
    def folders(node_id):
        folder_threads.append(threading.get_ident())
        result = actual_folders(node_id)
        # The same underlying folder must not be probed twice in one listing.
        return result + result
    with mock.patch.object(core, 'installed_at_of', side_effect=tracked), \
         mock.patch.object(manager, 'installed_folders_of', side_effect=folders):
        rows = await core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache')
    await asyncio.sleep(0)
    emit({'probes': len(probes), 'unique': len(set(probes)), 'callback_after': events[0],
          'off_loop': caller not in worker_threads, 'snapshots_on_loop': all(t == caller for t in folder_threads),
          'stamps': {k: row.get('installed_at') for k, row in rows.items()}, 'expected': expected})
asyncio.run(check())
''')
        self.assertEqual(data['stamps'], data['expected'])
        self.assertEqual(data['probes'], 12)
        self.assertEqual(data['unique'], 12)
        self.assertTrue(data['snapshots_on_loop'])
        self.assertTrue(data['off_loop'])
        self.assertLess(data['callback_after'], data['probes'])

    def test_multiple_versions_use_earliest_known_folder_birth(self):
        data = run('''
old = pack(nodes / '.disabled' / 'comfyui-foo@1_0_0', 'comfyui-foo', '1.0.0')
time.sleep(1.05)
new = pack(nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1')
asyncio.run(manager.reload('cache'))
rows = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))
emit({'old': stamp(old), 'new': stamp(new), 'actual': rows['ComfyUI-Foo'].get('installed_at'),
      'folder_count': len(manager.installed_folders_of('comfyui-foo'))})
''')
        self.assertEqual(data['folder_count'], 2)
        candidates = [s for s in (data['old'], data['new']) if s is not None]
        if candidates:
            self.assertEqual(data['actual'], min(candidates, key=datetime.fromisoformat))
        else:
            self.assertIsNone(data['actual'])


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
