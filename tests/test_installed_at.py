import asyncio
import errno
import json
import os
import platform
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
import yaml
from aiohttp import web

from _install_flags_testutil import GIT_LOCATION
import test_search_relevance_sort as grid
from js_lift import NODE, TEXT_OF_HTML, JsSource, run_node, slice_object_entry
from legacy_html_testutil import PACKAGE, generated_models, load_functions
from test_invalid_installation import core, custom_nodes, pack, reload  # noqa: F401 -- fixtures
from test_search_relevance_sort import open_grid  # noqa: F401 -- fixture

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_DIR = Path(os.environ.get("MANAGER_JS_DIR") or (REPO_ROOT / "comfyui_manager" / "js"))
JS = JsSource(JS_DIR)
CUSTOM_NODES_SRC = (JS_DIR / "custom-nodes-manager.js").read_text(encoding="utf-8")

legacy = pytest.mark.parametrize('core', ['legacy'], indirect=True)
glob = pytest.mark.parametrize('core', ['glob'], indirect=True)
gnu_stat = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='only Linux reads the creation time with GNU stat')


def stamp(path):
    info = os.stat(path)
    birth = getattr(info, 'st_birthtime', None)
    if birth is None and sys.platform == 'win32' and sys.version_info < (3, 12):
        # Legacy Windows Python reports creation, not metadata change, as ctime.
        birth = info.st_ctime
    elif birth is None and sys.platform.startswith('linux'):
        try:
            birth = int(subprocess.check_output(['stat', '-Lc', '%W', '--', str(path)], text=True).strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            birth = None
    if birth is None or birth <= 0:
        return None
    return datetime.fromtimestamp(birth, tz=timezone.utc).astimezone().isoformat(timespec='seconds')


def listed(core):  # noqa: F811
    return asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))


@pytest.fixture
def started_commands(monkeypatch):
    started_commands = []

    class Counted(subprocess.Popen):
        def __init__(self, args, *rest, **how):
            started_commands.append(args)
            super().__init__(args, *rest, **how)

    monkeypatch.setattr(subprocess, 'Popen', Counted)
    return started_commands


def stat_stand_in(tmp_path, monkeypatch, script):
    programs = tmp_path / 'programs'
    programs.mkdir()
    (programs / 'stat').write_text('#!/bin/sh\n' + script)
    (programs / 'stat').chmod(0o755)
    monkeypatch.setenv('PATH', str(programs))


@gnu_stat
@glob
def test_the_creation_time_of_every_folder_is_read_by_one_process(core, tmp_path, started_commands):  # noqa: F811
    folders = [tmp_path / name for name in ('plain', 'with space', 'new\nline', '\ud55c\uae00 \u30ce\u30fc\u30c9', '$(x) `y` "z"')]
    folders += [tmp_path / f'nodepack-{i}' for i in range(40)]
    for folder in folders:
        folder.mkdir()
    not_utf8 = os.path.join(os.fsencode(tmp_path), b'pack-\xff')
    try:
        os.mkdir(not_utf8)
        folders.append(Path(os.fsdecode(not_utf8)))
    except OSError:
        pass  # a file system that refuses a name that is not UTF-8
    folders.append(tmp_path / 'link to an older folder')
    folders[-1].symlink_to(REPO_ROOT, target_is_directory=True)
    expected = {str(folder): stamp(folder) for folder in folders}
    if None in expected.values():
        pytest.skip('no folder birth time on this filesystem')
    older = stamp(REPO_ROOT)
    del started_commands[:]

    actual = core.manager_util.creation_times([str(folder) for folder in folders])

    assert actual == expected
    assert actual[str(folders[-1])] == older != actual[str(folders[0])]
    assert [args[0] for args in started_commands] == ['stat']


@gnu_stat
@glob
def test_a_path_is_never_read_as_an_option_of_stat(core, tmp_path, monkeypatch):  # noqa: F811
    (tmp_path / '--help').mkdir()
    (tmp_path / '-c').mkdir()
    expected = {name: stamp(tmp_path / name) for name in ('--help', '-c')}
    if None in expected.values():
        pytest.skip('no folder birth time on this filesystem')
    monkeypatch.chdir(tmp_path)

    assert core.manager_util.creation_times(['--help', '-c']) == expected


@glob
def test_a_path_that_is_not_there_has_no_date_and_the_others_keep_theirs(core, tmp_path, started_commands):  # noqa: F811
    there = [tmp_path / 'first', tmp_path / 'last']
    for folder in there:
        folder.mkdir()
    expected = {str(folder): stamp(folder) for folder in there if stamp(folder) is not None}
    del started_commands[:]
    read = core.manager_util.creation_times

    assert read([str(there[0]), str(tmp_path / 'gone'), str(there[1])]) == expected
    assert read([str(tmp_path / 'gone')]) == {}
    assert read([]) == {}
    assert len(started_commands) <= 1


@gnu_stat
@glob
def test_a_folder_that_goes_away_while_the_dates_are_read_does_not_lose_the_others(core, tmp_path, monkeypatch):  # noqa: F811
    folders = [tmp_path / name for name in ('first', 'going', 'last')]
    for folder in folders:
        folder.mkdir()
    expected = {str(folder): stamp(folder) for folder in (folders[0], folders[2])}
    if None in expected.values():
        pytest.skip('no folder birth time on this filesystem')
    os_stat = os.stat

    def stat_and_remove(path, *rest, **how):
        info = os_stat(path, *rest, **how)
        if path == str(folders[1]):
            os.rmdir(path)
        return info

    monkeypatch.setattr(os, 'stat', stat_and_remove)

    assert core.manager_util.creation_times([str(folder) for folder in folders]) == expected
    assert not folders[1].exists()


@gnu_stat
@glob
@pytest.mark.parametrize('script', [
    'for x; do :; done; printf "0 %s\\0" "$x"',
    'for x; do :; done; printf "%s %s\\0" -1 "$x"',
    'echo "stat: unrecognized option: printf=%W %n" >&2; exit 1',
    'for x; do :; done; printf "%s %s\\0" - "$x"',
    None,
], ids=['birth 0', 'birth -1', 'a stat without --printf', 'a stat that prints - for the birth', 'no stat'])
def test_no_date_when_stat_does_not_tell_the_creation_time(core, tmp_path, monkeypatch, script):  # noqa: F811
    folder = tmp_path / 'nodepack'
    folder.mkdir()
    if script is None:
        monkeypatch.setenv('PATH', str(tmp_path))
    else:
        stat_stand_in(tmp_path, monkeypatch, script)

    assert core.manager_util.creation_times([str(folder)]) == {}


@gnu_stat
@glob
def test_no_date_when_stat_does_not_end(core, tmp_path, monkeypatch):  # noqa: F811
    run = mock.Mock(side_effect=subprocess.TimeoutExpired('stat', 5))
    monkeypatch.setattr(subprocess, 'run', run)

    assert core.manager_util.creation_times([str(tmp_path)]) == {}
    assert run.call_args.kwargs['timeout'] > 0


@gnu_stat
@glob
def test_no_date_when_the_paths_are_too_long_for_one_process(core, tmp_path, started_commands):  # noqa: F811
    paths = [f"{tmp_path}{'/' * i}{'/.' * j}" for i in range(1, 60) for j in range(1700, 1760)]
    with pytest.raises(OSError) as too_long:
        subprocess.run(['true', *paths])
    del started_commands[:]

    assert too_long.value.errno == errno.E2BIG
    assert os.path.samefile(paths[-1], tmp_path)
    assert core.manager_util.creation_times(paths) == {}
    assert len(started_commands) == 1


@glob
def test_where_the_creation_time_comes_from_on_each_platform(core, started_commands):  # noqa: F811
    read = core.manager_util.creation_times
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

    assert native == expected
    assert native_unknown == {}
    assert old_windows == expected
    assert new_windows_without_birth == {}
    assert another_system_without_birth == {}
    assert started_commands == []


def installed_route(core, mode='default'):  # noqa: F811
    handler = load_functions(PACKAGE / 'glob/manager_server.py', {'installed_list'}, {
        'core': core, 'web': web, 'asyncio': asyncio, 'routes': SimpleNamespace(get=lambda path: lambda handler: handler),
        'startup_time_installed_node_packs': {}})['installed_list']
    return json.loads(asyncio.run(handler(SimpleNamespace(query={'mode': mode}))).text)


@glob
def test_the_installed_route_reads_the_folders_off_the_event_loop(core, custom_nodes, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1', tracking=True)
    reload(core)
    read_on = []
    creation_times = core.manager_util.creation_times
    monkeypatch.setattr(core.manager_util, 'creation_times', lambda paths: read_on.append(threading.get_ident()) or creation_times(paths))

    answer = installed_route(core)

    assert list(answer) == ['ComfyUI-Foo']
    assert read_on and threading.get_ident() not in read_on


@glob
def test_the_installed_route_carries_the_date_of_the_folder_of_each_entry(core, custom_nodes, started_commands):  # noqa: F811
    folders = {
        'ComfyUI-Foo': pack(custom_nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1', tracking=True),
        'comfyui-baz': pack(custom_nodes / '.disabled' / 'comfyui-baz', 'comfyui-baz', '2.0.0', tracking=True),
        'zz clone \ud55c\uae00': pack(custom_nodes / 'zz clone \ud55c\uae00', git_url='https://github.com/example/zz-clone'),
        'old-style.disabled': pack(custom_nodes / 'old-style.disabled', git_url='https://github.com/example/old-style'),
        'ComfyUI-Bar-main': pack(custom_nodes / 'ComfyUI-Bar-main'),
        'Loose Folder': pack(custom_nodes / '.disabled' / 'Loose Folder'),
    }
    reload(core)
    expected = {name: stamp(folder) for name, folder in folders.items()}
    if None in expected.values():
        pytest.skip('no folder birth time on this filesystem')
    del started_commands[:]

    answer = installed_route(core)

    assert {name: (entry['enabled'], bool(entry.get('invalid_installation'))) for name, entry in answer.items()} == {
        'ComfyUI-Foo': (True, False), 'comfyui-baz': (False, False), 'zz clone \ud55c\uae00': (True, False),
        'old-style.disabled': (False, False), 'ComfyUI-Bar-main': (True, True), 'Loose Folder': (False, True)}
    assert {name: entry.get('installed_at') for name, entry in answer.items()} == expected
    assert all(datetime.fromisoformat(at).utcoffset() is not None for at in expected.values())
    assert len(started_commands) == (1 if sys.platform.startswith('linux') else 0)


@glob
def test_an_entry_carries_the_date_of_its_own_folder(core, custom_nodes, monkeypatch, tmp_path):  # noqa: F811
    other_root = tmp_path / 'other_custom_nodes'
    older = {'a version that is disabled': pack(custom_nodes / '.disabled' / 'comfyui-foo@1_0_0', 'comfyui-foo', '1.0.0', tracking=True),
             'a disabled copy': pack(custom_nodes / '.disabled' / 'ComfyUI-Bar'),
             'in the root that is read first': pack(other_root / 'comfyui-baz', 'comfyui-baz', '1.0.0', tracking=True),
             'zz-clone': pack(other_root / 'zz-clone', git_url='https://github.com/example/zz-clone')}
    time.sleep(1.05)
    newer = {'comfyui-foo': pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', '1.0.1', tracking=True),
             'ComfyUI-Bar': pack(custom_nodes / 'ComfyUI-Bar', git_url='https://github.com/example/ComfyUI-Bar'),
             'comfyui-baz': pack(custom_nodes / 'comfyui-baz', 'comfyui-baz', '2.0.0', tracking=True),
             'an invalid installation that the map leaves out': pack(custom_nodes / 'zz-clone')}
    monkeypatch.setattr(core, 'get_custom_nodes_paths', lambda: [str(other_root), str(custom_nodes)])
    reload(core)
    if stamp(custom_nodes) is None:
        pytest.skip('no folder birth time on this filesystem')

    answer = installed_route(core)

    assert {name: (entry['ver'], entry['installed_at']) for name, entry in answer.items()} == {
        'comfyui-foo': ('1.0.1', stamp(newer['comfyui-foo'])),
        'ComfyUI-Bar': ('0123456789abcdef0123456789abcdef01234567', stamp(newer['ComfyUI-Bar'])),
        'comfyui-baz': ('2.0.0', stamp(newer['comfyui-baz'])),
        'zz-clone': ('0123456789abcdef0123456789abcdef01234567', stamp(older['zz-clone']))}
    assert not {stamp(folder) for folder in older.values()} & {stamp(folder) for folder in newer.values()}


@glob
def test_a_disabled_entry_carries_the_date_of_its_folder_and_not_of_the_disabled_folder(core, custom_nodes):  # noqa: F811
    created = stamp(pack(custom_nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1', tracking=True))
    if created is None:
        pytest.skip('no folder birth time on this filesystem')
    manager = reload(core)
    time.sleep(1.05)

    assert manager.unified_disable('comfyui-foo', False).result
    assert {name: (entry['enabled'], entry.get('installed_at')) for name, entry in installed_route(core).items()} == {
        'comfyui-foo@1_0_1': (False, created)}
    assert stamp(custom_nodes / '.disabled') != created


@gnu_stat
@glob
def test_an_entry_has_no_date_when_the_file_system_keeps_no_creation_time(core, custom_nodes, tmp_path, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1', tracking=True)
    pack(custom_nodes / 'ComfyUI-Bar-main')
    reload(core)
    stat_stand_in(tmp_path, monkeypatch, 'for x; do :; done; printf "0 %s\\0" "$x"')

    assert installed_route(core) == {
        'ComfyUI-Foo': {'ver': '1.0.1', 'cnr_id': 'comfyui-foo', 'aux_id': None, 'enabled': True},
        'ComfyUI-Bar-main': {'ver': 'unknown', 'cnr_id': '', 'aux_id': None, 'enabled': True, 'invalid_installation': True}}


@glob
def test_no_process_is_started_when_no_nodepack_is_installed(core, custom_nodes, started_commands):  # noqa: F811
    assert installed_route(core) == {}
    assert started_commands == []


@glob
def test_the_models_of_the_api_carry_the_date(core, custom_nodes, monkeypatch):  # noqa: F811
    at = stamp(pack(custom_nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1', tracking=True))
    if at is None:
        pytest.skip('no folder birth time on this filesystem')
    reload(core)
    models = generated_models(monkeypatch)
    spec = yaml.safe_load((PACKAGE.parent / 'openapi.yaml').read_text(encoding='utf-8'))['components']['schemas']['ManagerPackInstalled']

    answer = models.InstalledPacksResponse.model_validate(installed_route(core)).model_dump(mode='json')
    state = models.TaskStateMessage(history={}, running_queue=[], pending_queue=[],
                                    installed_packs=core.get_installed_node_packs()).model_dump(mode='json')

    assert answer['ComfyUI-Foo']['installed_at'] == at
    assert state['installed_packs']['ComfyUI-Foo']['installed_at'] == at
    assert set(spec['properties']) == set(models.ManagerPackInstalled.model_fields)


@legacy
def test_installed_rows_carry_the_folder_date(core, custom_nodes):  # noqa: F811
    foo = pack(custom_nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1', tracking=True)
    baz = pack(custom_nodes / '.disabled' / 'comfyui-baz', 'comfyui-baz', '2.0.0', tracking=True)
    asyncio.run(core.unified_manager.reload('cache'))

    rows = listed(core)

    foo_at = rows['ComfyUI-Foo'].get('installed_at')
    assert rows['ComfyUI-Foo']['state'] == 'enabled'
    assert foo_at == stamp(foo)
    assert rows['comfyui-baz']['state'] == 'disabled'
    assert rows['comfyui-baz'].get('installed_at') == stamp(baz)
    assert rows['ComfyUI-Bar']['state'] == 'not-installed'
    assert rows['ComfyUI-Bar'].get('installed_at') is None
    if foo_at is not None:
        assert 'T' in foo_at
        assert foo_at[-6] in '+-'


@gnu_stat
@legacy
def test_a_row_whose_folder_date_is_not_known_has_no_date_and_the_other_rows_keep_theirs(core, custom_nodes, tmp_path, monkeypatch):  # noqa: F811
    pack(custom_nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1', tracking=True)
    pack(custom_nodes / '.disabled' / 'comfyui-baz', 'comfyui-baz', '2.0.0', tracking=True)
    pack(custom_nodes / 'ComfyUI-Bar', git_url='https://github.com/example/ComfyUI-Bar')
    stat_stand_in(tmp_path, monkeypatch, '''for x; do case "$x" in
        */ComfyUI-Foo) printf "0 %s\\0" "$x";;
        */comfyui-baz) printf "1600000000 %s\\0" "$x";;
        */ComfyUI-Bar) printf "1700000000 %s\\0" "$x";;
    esac; done''')

    rows = listed(core)

    assert {name: (rows[name]['state'], rows[name].get('installed_at')) for name in ('ComfyUI-Foo', 'comfyui-baz', 'ComfyUI-Bar')} == {
        'ComfyUI-Foo': ('enabled', None),
        'comfyui-baz': ('disabled', datetime.fromtimestamp(1600000000, tz=timezone.utc).astimezone().isoformat(timespec='seconds')),
        'ComfyUI-Bar': ('enabled', datetime.fromtimestamp(1700000000, tz=timezone.utc).astimezone().isoformat(timespec='seconds'))}
    assert 'installed_at' not in rows['ComfyUI-Foo']


@pytest.mark.parametrize('name, made', [
    ('zz-clone', {'git_url': 'https://github.com/example/zz-clone'}),
    ('ComfyUI-Foo', {'project_name': 'comfyui-foo', 'tracking': True}),
], ids=['outside the registry', 'of the registry'])
def test_the_first_disable_keeps_the_folder_of_the_nodepack(core, custom_nodes, name, made):  # noqa: F811
    manager = core.unified_manager
    folder = os.stat(pack(custom_nodes / name, **made)).st_ino
    asyncio.run(manager.reload('cache'))
    outside = next(iter(manager.unknown_active_nodes), None)

    assert manager.unified_disable(outside or 'comfyui-foo', outside is not None).result
    assert [os.stat(x).st_ino for x in (custom_nodes / '.disabled').iterdir()] == [folder]


@legacy
def test_installed_date_survives_file_change_and_disable_enable(core, custom_nodes):  # noqa: F811
    manager = core.unified_manager
    foo = pack(custom_nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1', tracking=True)
    asyncio.run(manager.reload('cache'))
    seen = {'first': listed(core)['ComfyUI-Foo'].get('installed_at')}
    birth = stamp(foo)
    ctime = os.stat(foo).st_ctime_ns
    time.sleep(1.05)
    (foo / 'new.py').write_text('# created by update')
    changed_ctime = os.stat(foo).st_ctime_ns
    seen['updated'] = listed(core)['ComfyUI-Foo'].get('installed_at')
    disabled = manager.unified_disable('comfyui-foo', False).result
    seen['after_disable'] = listed(core)['ComfyUI-Foo'].get('installed_at')
    enabled = manager.unified_enable('comfyui-foo', '1.0.1').result
    seen['after_enable'] = listed(core)['ComfyUI-Foo'].get('installed_at')

    assert disabled
    assert enabled
    if birth is None:
        pytest.skip('no folder birth time on this filesystem')
    if sys.platform != 'win32':
        assert changed_ctime != ctime
    for field in ('first', 'updated', 'after_disable', 'after_enable'):
        assert seen[field] == birth, field


@legacy
@pytest.mark.skipif(os.name == 'nt', reason='uses the native non-Windows manager git-pull path')
def test_installed_date_survives_manager_git_update(core, custom_nodes, monkeypatch):  # noqa: F811
    for name in GIT_LOCATION:
        monkeypatch.delenv(name, raising=False)
    source = custom_nodes.parent / 'source'
    source.mkdir()
    repo = core.git.Repo.init(source)
    with repo.config_writer() as config:
        config.set_value('user', 'name', 'Test')
        config.set_value('user', 'email', 'test@example.invalid')
    (source / '__init__.py').write_text('NODE_CLASS_MAPPINGS = {}')
    repo.index.add(['__init__.py'])
    repo.index.commit('initial')
    folder = custom_nodes / 'clone'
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

    result = core.unified_manager.repo_update(str(folder), return_postinstall=True, instant_execution=True)

    assert result.result
    assert (folder / 'new.py').is_file()
    assert os.stat(folder).st_ctime_ns != ctime
    assert first == birth
    assert core.manager_util.creation_times([str(folder)]).get(str(folder)) == birth


@legacy
def test_the_list_reads_the_dates_once_and_off_the_event_loop(core, custom_nodes, monkeypatch, started_commands):  # noqa: F811
    manager = core.unified_manager
    registry = []
    for i in range(12):
        node_id = f'comfyui-probe-{i}'
        registry.append({'id': node_id, 'name': node_id, 'repository': f'https://github.com/example/{node_id}',
                         'publisher': {'name': 'example'}, 'description': '', 'latest_version': {'version': '1.0.0'}})
        pack(custom_nodes / node_id, node_id, '1.0.0', tracking=True)

    async def get_cnr_data(*args, **kwargs):
        return registry

    async def get_data_by_mode(mode, filename, channel_url=None):
        return {'custom_nodes': []}

    monkeypatch.setattr(core.cnr_utils, 'get_cnr_data', get_cnr_data)
    monkeypatch.setattr(core, 'get_data_by_mode', get_data_by_mode)
    expected = {node['id']: stamp(custom_nodes / node['id']) for node in registry}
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
            if threading.get_ident() != caller:
                assert loop_ran.wait(2), 'event loop did not run while the dates were read'
            return actual(paths)

        def folders(node_id):
            folder_threads.append(threading.get_ident())
            result = actual_folders(node_id)
            return result + result

        with mock.patch.object(core.manager_util, 'creation_times', side_effect=tracked), \
             mock.patch.object(manager, 'installed_folders_of', side_effect=folders):
            rows = await core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache')
        return {'reads': reads, 'off_loop': caller not in worker_threads,
                'snapshots_on_loop': all(t == caller for t in folder_threads),
                'stamps': {k: row.get('installed_at') for k, row in rows.items()}}

    data = asyncio.run(check())

    assert data['stamps'] == expected
    assert len(data['reads']) == 1
    assert sorted(data['reads'][0]) == sorted(str(custom_nodes / node['id']) for node in registry)
    assert data['snapshots_on_loop']
    assert data['off_loop']
    assert len(started_commands) == (1 if sys.platform.startswith('linux') else 0)


@legacy
def test_multiple_versions_use_earliest_known_folder_birth(core, custom_nodes):  # noqa: F811
    old = pack(custom_nodes / '.disabled' / 'comfyui-foo@1_0_0', 'comfyui-foo', '1.0.0', tracking=True)
    time.sleep(1.05)
    new = pack(custom_nodes / 'ComfyUI-Foo', 'comfyui-foo', '1.0.1', tracking=True)
    asyncio.run(core.unified_manager.reload('cache'))

    actual = listed(core)['ComfyUI-Foo'].get('installed_at')

    assert len(core.unified_manager.installed_folders_of('comfyui-foo')) == 2
    candidates = [s for s in (stamp(old), stamp(new)) if s is not None]
    if candidates:
        assert actual == min(candidates, key=datetime.fromisoformat)
    else:
        assert actual is None


def _lift_installed_formatter() -> str:
    start = CUSTOM_NODES_SRC.index("id: 'installed_at',")
    end = CUSTOM_NODES_SRC.index("\n\t\t}", start)
    block = CUSTOM_NODES_SRC[start:end]
    marker = "formatter:"
    return block[block.index(marker) + len(marker):].strip()


@pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")
def test_column_formatter():
    script = "\n".join([
        TEXT_OF_HTML,
        JS.lift_declaration("common.js", "export function sanitizeHTML(").replace("export ", ""),
        JS.lift_span("common.js", "export function getTimeAgo(", "'in a year', diff < 0);").replace("export ", "", 1) + "\n}",
        "const fmt = %s;" % _lift_installed_formatter(),
        "const at = '2025-05-03T10:00:00+02:00';",
        "console.log(JSON.stringify([fmt(at, {installed_at: at}), fmt('\u2014', {}), fmt('', {installed_at: ''}), fmt(-1, {installed_at: -1})]));",
    ])
    values = run_node(script)
    assert ">2025-05-03</span>" in values[0]
    assert "</span>" in values[0]
    assert values[1:] == ['N/A', 'N/A', 'N/A']


def test_the_grid_shows_n_a_in_a_row_that_has_no_date(open_grid, monkeypatch):  # noqa: F811
    column = slice_object_entry(grid.JS.text(grid.MANAGER), "id: 'installed_at'")
    monkeypatch.setattr(grid, 'OPEN_GRID', grid.OPEN_GRID.replace(
        '{%(last_update_column)s}]', '{%(last_update_column)s}, {' + column.replace('%', '%%') + '}]'))
    rows = [{'title': 'installed', 'installed_at': '2025-05-03T10:00:00+02:00'}, {'title': 'not installed'}]
    for row in rows:
        row.update(author='author', description='nodes', stars=1)

    page = open_grid(rows)

    assert page.evaluate("() => [...document.querySelectorAll('.tg-body .cn-pack-installed-at')].map(cell => cell.innerText.trim())") == ['2025-05-03', 'N/A']
