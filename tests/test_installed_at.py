"""Installed packs carry the folder creation time as `installed_at`.

Issue #1788 asks for an installed date next to the existing updated date,
and #842 asks for the same column so recently installed packs can be found
and uninstalled. The date comes from the installed folder itself: its
creation time when the filesystem exposes it, or no date otherwise.
"""
import os
import sys
import unittest
from datetime import datetime
from pathlib import Path

import pytest

import test_search_relevance_sort as grid
from js_lift import NODE, TEXT_OF_HTML, JsSource, run_node, slice_object_entry
from test_install_flags_config import _run_child
from test_search_relevance_sort import open_grid  # noqa: F401 -- fixture

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_DIR = Path(os.environ.get("MANAGER_JS_DIR") or (REPO_ROOT / "js"))
JS = JsSource(JS_DIR)
CUSTOM_NODES_SRC = (JS_DIR / "custom-nodes-manager.js").read_text(encoding="utf-8")

PRELUDE = '''
import asyncio, pathlib, platform, time, subprocess
from datetime import datetime, timezone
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
    return datetime.fromtimestamp(birth, tz=timezone.utc).astimezone().isoformat(timespec='seconds')

started_commands = []

class Counted(subprocess.Popen):
    def __init__(self, args, *rest, **how):
        started_commands.append(args)
        super().__init__(args, *rest, **how)

subprocess.Popen = Counted

def stat_stand_in(script):
    programs = pathlib.Path(tmp) / 'programs'
    programs.mkdir()
    (programs / 'stat').write_text('#!/bin/sh\\n' + script)
    (programs / 'stat').chmod(0o755)
    os.environ['PATH'] = str(programs)

def emit(value):
    print()
    print(json.dumps(value))
'''


def run(body):
    return _run_child(PRELUDE + body)


gnu_stat = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='only Linux reads the creation time with GNU stat')
NO_BIRTH_TIME = 'no folder birth time on this filesystem'


@gnu_stat
def test_the_creation_time_of_every_folder_is_read_by_one_process():
    data = run('''
there = pathlib.Path(tmp)
folders = [there / name for name in ('plain', 'with space', 'new\\nline', '\\ud55c\\uae00 \\u30ce\\u30fc\\u30c9', '$(x) `y` "z"')]
folders += [there / f'nodepack-{i}' for i in range(40)]
for folder in folders:
    folder.mkdir()
not_utf8 = os.path.join(os.fsencode(there), b'pack-\\xff')
try:
    os.mkdir(not_utf8)
    folders.append(pathlib.Path(os.fsdecode(not_utf8)))
except OSError:
    pass  # a file system that refuses a name that is not UTF-8
repository = os.getcwd()
folders.append(there / 'link to an older folder')
folders[-1].symlink_to(repository, target_is_directory=True)
expected = {str(folder): stamp(folder) for folder in folders}
older = stamp(repository)
del started_commands[:]
actual = core.manager_util.creation_times([str(folder) for folder in folders])
emit({'actual': actual, 'expected': expected, 'of the link': actual.get(str(folders[-1])), 'older': older,
      'of a new folder': actual.get(str(folders[0])), 'started_commands': [args[0] for args in started_commands]})
''')
    if None in data['expected'].values():
        pytest.skip(NO_BIRTH_TIME)
    assert data['actual'] == data['expected']
    assert data['of the link'] == data['older'] != data['of a new folder']
    assert data['started_commands'] == ['stat']


@gnu_stat
def test_a_path_is_never_read_as_an_option_of_stat():
    data = run('''
os.chdir(tmp)
os.mkdir('--help')
os.mkdir('-c')
emit({'actual': core.manager_util.creation_times(['--help', '-c']), 'expected': {name: stamp(name) for name in ('--help', '-c')}})
''')
    if None in data['expected'].values():
        pytest.skip(NO_BIRTH_TIME)
    assert data['actual'] == data['expected']


def test_a_path_that_is_not_there_has_no_date_and_the_others_keep_theirs():
    data = run('''
there = [str(nodes / 'first'), str(nodes / 'last')]
for folder in there:
    os.mkdir(folder)
gone = str(nodes / 'gone')
expected = {folder: stamp(folder) for folder in there if stamp(folder) is not None}
del started_commands[:]
read = core.manager_util.creation_times
emit({'among the others': read([there[0], gone, there[1]]), 'alone': read([gone]), 'no path': read([]),
      'expected': expected, 'started_commands': len(started_commands)})
''')
    assert data['among the others'] == data['expected']
    assert data['alone'] == {}
    assert data['no path'] == {}
    assert data['started_commands'] <= 1


@gnu_stat
def test_a_folder_that_goes_away_while_the_dates_are_read_does_not_lose_the_others():
    data = run('''
folders = [str(nodes / name) for name in ('first', 'going', 'last')]
for folder in folders:
    os.mkdir(folder)
expected = {folder: stamp(folder) for folder in (folders[0], folders[2])}
os_stat = os.stat

def stat_and_remove(path, *rest, **how):
    info = os_stat(path, *rest, **how)
    if path == folders[1]:
        os.rmdir(path)
    return info

with mock.patch.object(os, 'stat', stat_and_remove):
    actual = core.manager_util.creation_times(folders)
emit({'actual': actual, 'expected': expected, 'gone': not os.path.exists(folders[1])})
''')
    if None in data['expected'].values():
        pytest.skip(NO_BIRTH_TIME)
    assert data['actual'] == data['expected']
    assert data['gone']


@gnu_stat
@pytest.mark.parametrize('script', [
    'for x; do :; done; printf "0 %s\\0" "$x"',
    'for x; do :; done; printf "%s %s\\0" -1 "$x"',
    'echo "stat: unrecognized option: printf=%W %n" >&2; exit 1',
    'for x; do :; done; printf "%s %s\\0" - "$x"',
    None,
], ids=['birth 0', 'birth -1', 'a stat without --printf', 'a stat that prints - for the birth', 'no stat'])
def test_no_date_when_stat_does_not_tell_the_creation_time(script):
    data = run(f'''
folder = nodes / 'nodepack'
folder.mkdir()
script = {script!r}
if script is None:
    os.environ['PATH'] = tmp
else:
    stat_stand_in(script)
emit(core.manager_util.creation_times([str(folder)]))
''')
    assert data == {}


@gnu_stat
def test_no_date_when_stat_does_not_end():
    data = run('''
with mock.patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired('stat', 5)) as stat:
    actual = core.manager_util.creation_times([tmp])
emit({'actual': actual, 'timeout': stat.call_args.kwargs['timeout']})
''')
    assert data['actual'] == {}
    assert data['timeout'] > 0


@gnu_stat
def test_no_date_when_the_paths_are_too_long_for_one_process():
    data = run('''
import errno
paths = [f"{tmp}{'/' * i}{'/.' * j}" for i in range(1, 60) for j in range(1700, 1760)]
try:
    subprocess.run(['true', *paths])
    too_long = False
except OSError as error:
    too_long = error.errno == errno.E2BIG
del started_commands[:]
actual = core.manager_util.creation_times(paths)
emit({'too_long': too_long, 'same_folder': os.path.samefile(paths[-1], tmp), 'actual': actual, 'started_commands': len(started_commands)})
''')
    assert data == {'too_long': True, 'same_folder': True, 'actual': {}, 'started_commands': 1}


@gnu_stat
def test_a_row_whose_folder_date_is_not_known_has_no_date_and_the_other_rows_keep_theirs():
    data = run('''
pack(nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1')
pack(nodes / '.disabled' / 'comfyui-baz', 'comfyui-baz', '2.0.0')
stat_stand_in(r"""for x; do case "$x" in
    */ComfyUI-Foo) printf "0 %s\\0" "$x";;
    */comfyui-baz) printf "1600000000 %s\\0" "$x";;
esac; done""")
rows = asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))
emit({'rows': {name: [rows[name]['state'], rows[name].get('installed_at', 'no key')] for name in ('ComfyUI-Foo', 'comfyui-baz')},
      'known': datetime.fromtimestamp(1600000000, tz=timezone.utc).astimezone().isoformat(timespec='seconds')})
''')
    assert data['rows'] == {'ComfyUI-Foo': ['enabled', 'no key'], 'comfyui-baz': ['disabled', data['known']]}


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

    def test_the_first_disable_keeps_the_folder_of_the_nodepack(self):
        outside = '''
folder = nodes / 'zz-clone'
(folder / '.git').mkdir(parents=True)
(folder / '__init__.py').write_text('NODE_CLASS_MAPPINGS = {}\\n')
(folder / '.git' / 'HEAD').write_text('0123456789abcdef0123456789abcdef01234567\\n')
(folder / '.git' / 'config').write_text('[remote "origin"]\\n\\turl = https://github.com/example/zz-clone\\n')
'''
        of_the_registry = "folder = pack(nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1')\n"
        for kind, made in (('outside the registry', outside), ('of the registry', of_the_registry)):
            with self.subTest(kind):
                data = run(made + '''
asyncio.run(manager.reload('cache'))
before = os.stat(folder).st_ino
outside = next(iter(manager.unknown_active_nodes), None)
disabled = manager.unified_disable(outside or 'comfyui-foo', outside is not None).result
emit({'disabled': disabled, 'same_folder': [os.stat(x).st_ino for x in (nodes / '.disabled').iterdir()] == [before]})
''')
                self.assertEqual(data, {'disabled': True, 'same_folder': True})

    def test_installed_date_survives_file_change_and_disable_enable(self):
        data = run('''
foo = pack(nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1')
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
first = core.manager_util.creation_times([str(folder)]).get(str(folder))
birth = stamp(folder)
ctime = os.stat(folder).st_ctime_ns
time.sleep(1.05)
(source / 'new.py').write_text('# created by update')
repo.index.add(['new.py'])
repo.index.commit('add file')
repo.close()
result = manager.repo_update(str(folder), return_postinstall=True, instant_execution=True)
second = core.manager_util.creation_times([str(folder)]).get(str(folder))
emit({'first': first, 'birth': birth, 'after_update': second, 'success': result.result,
      'new_file': (folder / 'new.py').is_file(), 'ctime_changed': os.stat(folder).st_ctime_ns != ctime})
''')
        self.assertTrue(data['success'])
        self.assertTrue(data['new_file'])
        self.assertTrue(data['ctime_changed'])
        self.assertEqual(data['first'], data['birth'])
        self.assertEqual(data['after_update'], data['birth'])

    def test_where_the_creation_time_comes_from_on_each_platform(self):
        data = run('''
read = core.manager_util.creation_times
del started_commands[:]
with mock.patch.object(os, 'stat', return_value=SimpleNamespace(st_birthtime=100, st_ctime=200)):
    native = read(['pack'])
with mock.patch.object(os, 'stat', return_value=SimpleNamespace(st_birthtime=0, st_ctime=200)):
    native_unknown = read(['pack'])
with mock.patch.object(os, 'stat', return_value=SimpleNamespace(st_ctime=100)), \
     mock.patch.object(platform, 'system', return_value='Windows'), \
     mock.patch.object(sys, 'version_info', (3, 11)):
    old_windows = read(['pack'])
with mock.patch.object(os, 'stat', return_value=SimpleNamespace(st_ctime=100)), \
     mock.patch.object(platform, 'system', return_value='Windows'), \
     mock.patch.object(sys, 'version_info', (3, 12)):
    new_windows_without_birth = read(['pack'])
with mock.patch.object(os, 'stat', return_value=SimpleNamespace(st_ctime=100)), \
     mock.patch.object(platform, 'system', return_value='Darwin'):
    another_system_without_birth = read(['pack'])
expected = {'pack': datetime.fromtimestamp(100, tz=timezone.utc).astimezone().isoformat(timespec='seconds')}
emit({'native': native, 'expected': expected, 'native_unknown': native_unknown, 'old_windows': old_windows,
      'new_windows_without_birth': new_windows_without_birth,
      'another_system_without_birth': another_system_without_birth, 'started_commands': started_commands})
''')
        self.assertEqual(data['native'], data['expected'])
        self.assertEqual(data['native_unknown'], {})
        self.assertEqual(data['old_windows'], data['expected'])
        self.assertEqual(data['new_windows_without_birth'], {})
        self.assertEqual(data['another_system_without_birth'], {})
        self.assertEqual(data['started_commands'], [])

    def test_the_list_reads_the_dates_once_and_off_the_event_loop(self):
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
del started_commands[:]
async def check():
    loop = asyncio.get_running_loop()
    caller = threading.get_ident()
    actual = core.manager_util.creation_times
    reads = []
    loop_ran = threading.Event()
    folder_threads = []
    worker_threads = set()
    actual_folders = manager.installed_folders_of
    def tracked(paths):
        paths = list(paths)
        worker_threads.add(threading.get_ident())
        reads.append(paths)
        loop.call_soon_threadsafe(loop_ran.set)
        # In a worker, wait for the real event-loop callback. On the
        # broken inline path do not block artificially; assertions fail.
        if threading.get_ident() != caller:
            assert loop_ran.wait(2), 'event loop did not run while the dates were read'
        return actual(paths)
    def folders(node_id):
        folder_threads.append(threading.get_ident())
        result = actual_folders(node_id)
        # The same underlying folder must not be probed twice in one listing.
        return result + result
    with mock.patch.object(core.manager_util, 'creation_times', side_effect=tracked), \
         mock.patch.object(manager, 'installed_folders_of', side_effect=folders):
        rows = await core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache')
    emit({'reads': reads, 'folders': sorted(str(nodes / node['id']) for node in REGISTRY),
          'off_loop': caller not in worker_threads, 'snapshots_on_loop': all(t == caller for t in folder_threads),
          'stamps': {k: row.get('installed_at') for k, row in rows.items()}, 'expected': expected, 'started_commands': len(started_commands)})
asyncio.run(check())
''')
        self.assertEqual(data['stamps'], data['expected'])
        self.assertEqual(len(data['reads']), 1)
        self.assertEqual(sorted(data['reads'][0]), data['folders'])
        self.assertTrue(data['snapshots_on_loop'])
        self.assertTrue(data['off_loop'])
        self.assertEqual(data['started_commands'], 1 if sys.platform.startswith('linux') else 0)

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
            "const at = '2025-05-03T10:00:00+02:00';",
            "console.log(JSON.stringify([fmt(at, {installed_at: at}), fmt('\u2014', {}), fmt('', {installed_at: ''}), fmt(-1, {installed_at: -1})]));",
        ])
        values = run_node(script)
        self.assertIn(">2025-05-03</span>", values[0])
        self.assertIn("</span>", values[0])
        self.assertEqual(values[1:], ['N/A', 'N/A', 'N/A'])


def test_the_grid_shows_n_a_in_a_row_that_has_no_date(open_grid, monkeypatch):  # noqa: F811
    column = slice_object_entry(grid.JS.text(grid.MANAGER), "id: 'installed_at'")
    monkeypatch.setattr(grid, 'OPEN_GRID', grid.OPEN_GRID.replace(
        '{%(last_update_column)s}]', '{%(last_update_column)s}, {' + column.replace('%', '%%') + '}]'))
    rows = [{'title': 'installed', 'installed_at': '2025-05-03T10:00:00+02:00'}, {'title': 'not installed'}]
    for row in rows:
        row.update(author='author', description='nodes', stars=1)

    page = open_grid(rows)

    assert page.evaluate("() => [...document.querySelectorAll('.tg-body .cn-pack-installed-at')].map(cell => cell.innerText.trim())") == ['2025-05-03', 'N/A']
