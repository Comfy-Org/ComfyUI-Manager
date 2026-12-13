"""A folder whose own permissions forbid writing cannot be emptied, and on Linux it cannot be moved to another folder
either, as a folder that another process holds on Windows. On Windows, a file that the process holds open does the same.
"""
import logging
import os
import platform
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

from test_check_update_server import ON_DISK, run as run_child
from test_invalid_installation import run
from test_version_switch_old_files import startup_functions

locked_by_permissions = pytest.mark.skipif(
    os.name == 'nt' or sys.platform == 'darwin' or (hasattr(os, 'geteuid') and os.geteuid() == 0),
    reason="needs a folder that its own permissions keep from being emptied and moved, as Linux does for a user who is not root")
held_open_on_windows = pytest.mark.skipif(os.name != 'nt', reason="needs Windows, which refuses to delete a file that is open or to move its folder")

LOCKED = '''
def reserved():
    path = pathlib.Path(core.manager_startup_script_path) / 'install-scripts.txt'
    return [ast.literal_eval(line) for line in path.read_text().splitlines()] if path.exists() else []

def locked(folder):
    (folder / 'nodes.py').write_text('')
    folder.chmod(0o555)

def restart_data():
    return {'nodes': str(nodes), 'script': str(pathlib.Path(core.manager_startup_script_path) / 'install-scripts.txt')}
'''


PUT_OFF = 'Removal has not completed. Scheduled for deletion upon restart: '



def restart(monkeypatch, data):
    startup = startup_functions(lambda name, module: monkeypatch.setitem(sys.modules, name, module),
                                script_list_path=data['script'], shutil=shutil, platform=platform, subprocess=subprocess,
                                folder_paths=types.SimpleNamespace(get_folder_paths=lambda name: [data['nodes']]))
    errors = []
    monkeypatch.setattr(logging, 'error', errors.append)
    startup['execute_startup_script']()
    return errors

@locked_by_permissions
def test_uninstall_that_is_put_off_to_the_restart_does_not_report_the_nodepack_as_removed(monkeypatch):
    data = run(LOCKED + '''
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
locked(folder)
result = manager.unified_uninstall('comfyui-foo', False)
folder.chmod(0o755)
emit({'ok': result.result, 'msg': result.msg, 'active': list(manager.active_nodes.get('comfyui-foo') or []),
      'reserved': reserved(), 'files': sorted(x.name for x in folder.iterdir()), 'folder': str(folder), **restart_data()})
''')
    assert data['ok'] is False
    assert data['msg'] == PUT_OFF + data['folder']
    assert data['active'] == ['1.0.1', data['folder']]
    assert data['reserved'] == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', data['folder']]]
    assert data['files'] == ['.tracking', '__init__.py', 'nodes.py', 'pyproject.toml']

    assert restart(monkeypatch, data) == []
    assert not Path(data['folder']).exists()


@locked_by_permissions
def test_uninstall_removes_the_versions_it_deleted_and_keeps_the_one_put_off_to_the_restart():
    data = run(LOCKED + '''
enabled = pack('comfyui-foo', 'comfyui-foo', tracking=True)
disabled = pack('.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
reload()
locked(enabled)
result = manager.unified_uninstall('comfyui-foo', False)
enabled.chmod(0o755)
emit({'ok': result.result, 'active': list(manager.active_nodes.get('comfyui-foo') or []),
      'inactive': dict(manager.cnr_inactive_nodes.get('comfyui-foo') or {}), 'disabled': disabled.exists(),
      'reserved': [x[2] for x in reserved()], 'enabled': str(enabled)})
''')
    assert data['ok'] is False
    assert data['active'] == ['1.0.1', data['enabled']]
    assert data['disabled'] is False
    assert data['inactive'] == {}
    assert data['reserved'] == [data['enabled']]


@locked_by_permissions
def test_uninstall_keeps_the_disabled_versions_put_off_to_the_restart(monkeypatch):
    data = run(LOCKED + '''
enabled = pack('comfyui-foo', 'comfyui-foo', tracking=True)
version = pack('.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
nightly = pack('.disabled/comfyui-foo@nightly', git_url=FOO_URL)
reload()
locked(version)
locked(nightly)
result = manager.unified_uninstall('comfyui-foo', False)
version.chmod(0o755)
nightly.chmod(0o755)
emit({'ok': result.result, 'msg': result.msg, 'enabled': enabled.exists(), 'active': manager.active_nodes.get('comfyui-foo'),
      'inactive': dict(manager.cnr_inactive_nodes.get('comfyui-foo') or {}),
      'nightly': manager.nightly_inactive_nodes.get('comfyui-foo'), 'reserved': [x[2] for x in reserved()],
      'version': str(version), 'nightly folder': str(nightly), **restart_data()})
''')
    assert data['ok'] is False
    assert data['msg'] == PUT_OFF + f"{data['nightly folder']}, {data['version']}"
    assert data['enabled'] is False
    assert data['active'] is None
    assert data['inactive'] == {'1.0.0': data['version']}
    assert data['nightly'] == data['nightly folder']
    assert data['reserved'] == [data['nightly folder'], data['version']]

    assert restart(monkeypatch, data) == []
    assert not Path(data['nightly folder']).exists()
    assert not Path(data['version']).exists()


def test_an_uninstall_that_deletes_the_folder_leaves_the_reinstall_to_run_its_installation_script():
    data = run(LOCKED + '''
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
result = manager.unified_uninstall('comfyui-foo', False)
removed = [result.result, folder.exists(), manager.active_nodes.get('comfyui-foo'), reserved()]
registry_api()
install = asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1'))
installed = manager.execute_install_script.call_count
reinstall = asyncio.run(manager.reinstall_by_id('comfyui-foo', '1.0.1'))
emit({'removed': removed, 'install': install.result, 'reinstall': reinstall.result,
      'scripts': [installed, manager.execute_install_script.call_count], 'downloads': core.manager_downloader.download_url.call_count})
''')
    assert data == {'removed': [True, False, None, []], 'install': True, 'reinstall': True, 'scripts': [1, 2], 'downloads': 2}


@locked_by_permissions
def test_cm_cli_tells_that_the_deletion_is_put_off_to_the_restart():
    data = run(LOCKED + '''
import io, rich.console
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
locked(folder)
out = io.StringIO()
uninstall_node = cm_cli_function('uninstall_node', {
    'unified_manager': manager, 'print': rich.console.Console(file=out, width=1000, color_system=None).print})
uninstall_node('comfyui-foo')
folder.chmod(0o755)
emit({'cli': [x.strip() for x in out.getvalue().splitlines()], 'folder': str(folder)})
''')
    assert data['cli'] == ["ERROR: An error occurred while uninstalling 'comfyui-foo'.", PUT_OFF + data['folder']]


@held_open_on_windows
def test_uninstall_of_a_nodepack_with_an_open_file_is_put_off_to_the_restart(monkeypatch):
    data = run(LOCKED + '''
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
held = open(folder / '__init__.py')
result = manager.unified_uninstall('comfyui-foo', False)
first = {'ok': result.result, 'msg': result.msg, 'active': list(manager.active_nodes.get('comfyui-foo') or []),
         'reserved': reserved(), 'files': sorted(x.name for x in folder.iterdir())}
held.close()
emit({'first': first, 'folder': str(folder), **restart_data()})
''')
    first = data['first']
    assert first['ok'] is False
    assert first['msg'] == PUT_OFF + data['folder']
    assert first['active'] == ['1.0.1', data['folder']]
    assert first['reserved'] == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', data['folder']]]
    assert '__init__.py' in first['files']

    assert restart(monkeypatch, data) == []
    assert not Path(data['folder']).exists()


AROUND = '''
def scripts_around(pending, newline='\\n'):
    script = pathlib.Path(core.manager_startup_script_path) / 'install-scripts.txt'
    script.parent.mkdir(parents=True, exist_ok=True)
    others = [str([str(nodes / 'comfyui-bar'), '#LAZY-INSTALL-SCRIPT', sys.executable]).encode(), b'',
              str([str(nodes / 'comfyui-bar'), sys.executable, '-m', 'pip', 'install', 'bar']).encode(),
              str(['comfyui-foo', '#LAZY-DELETE-NODEPACK']).encode(), b'not a script \\xff']
    nl = newline.encode()
    script.write_bytes(nl.join(others[:2] + [str(pending).encode()] + others[2:]) + nl)
    return script, nl.join(others) + nl

def put_off(path):
    return ['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(path)]

FOO_SPELLED_OTHERWISE = os.path.join(str(nodes), '.', 'comfyui-foo')
'''

AT_ONCE = {
    'install of a registry version': ("registry_api()",
                                      "asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1'))", "nodes / 'comfyui-foo'"),
    'version switch': ("pack('comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)\nreload()\nregistry_api()\n"
                       "core.manager_downloader.basic_download_url = core.manager_downloader.download_url",
                       "asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1'))", "nodes / 'comfyui-foo'"),
    'reinstall': ("pack('comfyui-foo', 'comfyui-foo', tracking=True)\nreload()\nregistry_api()",
                  "asyncio.run(manager.reinstall_by_id('comfyui-foo', '1.0.1'))", "nodes / 'comfyui-foo'"),
    'nightly over the registry version': ("pack('comfyui-foo', 'comfyui-foo', tracking=True)\nreload()\nclone_stand_in()",
                                          "asyncio.run(manager.install_by_id('comfyui-foo', 'nightly', repo_url=FOO_URL))",
                                          "nodes / 'comfyui-foo'"),
    'registry version over the nightly': ("pack('comfyui-foo', 'comfyui-foo', git_url=FOO_URL)\nreload()\nregistry_api()",
                                          "asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1'))", "nodes / 'comfyui-foo'"),
    'clone of an unknown nodepack': ("clone_stand_in()",
                                     "asyncio.run(manager.install_by_id('ComfyUI-Bar', 'unknown', repo_url=BAR_URL))",
                                     "nodes / 'ComfyUI-Bar'"),
    'install by git url': ("clone_stand_in()", "asyncio.run(core.gitclone_install('https://github.com/example/ComfyUI-New'))",
                           "nodes / 'ComfyUI-New'"),
    'enable': ("pack('.disabled/comfyui-foo@1_0_1', 'comfyui-foo', tracking=True)\nreload()",
               "manager.unified_enable('comfyui-foo', '1.0.1')", "nodes / 'comfyui-foo'"),
    'disable': ("pack('comfyui-foo', 'comfyui-foo', tracking=True)\nreload()",
                "manager.unified_disable('comfyui-foo', False)", "nodes / '.disabled' / 'comfyui-foo@1_0_1'"),
    'uninstall': ("pack('comfyui-foo', 'comfyui-foo', tracking=True)\nreload()",
                  "manager.unified_uninstall('comfyui-foo', False)", "nodes / 'comfyui-foo'"),
    'uninstall of an unknown nodepack': ("pack('ComfyUI-Bar', git_url=BAR_URL)\nreload()",
                                         "manager.unified_uninstall('ComfyUI-Bar', True)", "nodes / 'ComfyUI-Bar'"),
}


@pytest.mark.parametrize('action', AT_ONCE)
def test_an_action_at_once_removes_the_put_off_deletion_of_its_path_and_keeps_the_other_lines(action):
    setup, act, path = AT_ONCE[action]
    data = run(LOCKED + AROUND + f'''
{setup}
script, kept = scripts_around(put_off({path}))
result = {act}
emit({{'ok': result.result, 'msg': result.msg, 'kept': script.read_bytes() == kept}})
''')
    assert data == {'ok': True, 'msg': None, 'kept': True}


HELD_SCRIPTS = '''
def held(src, dst):
    raise PermissionError(13, 'The process cannot access the file because it is being used by another process', dst)

def on_disk_now():
    return sorted((path.relative_to(nodes).as_posix(), path.stat().st_size if path.is_file() else None) for path in nodes.rglob('*'))
'''


@pytest.mark.parametrize('action', [action for action in AT_ONCE if not action.startswith('uninstall')])
def test_an_action_that_puts_a_nodepack_where_a_deletion_is_put_off_fails_with_nothing_changed_when_the_deletion_cannot_be_taken_back(action):
    setup, act, path = AT_ONCE[action]
    data = run(LOCKED + AROUND + HELD_SCRIPTS + f'''
{setup}
script, _ = scripts_around(put_off({path}))
before = [script.read_bytes(), on_disk_now()]
os.replace = held
try:
    answer = {act}.result
except OSError:
    answer = 'raised'
emit({{'answer': answer, 'unchanged': [script.read_bytes(), on_disk_now()] == before}})
''')
    assert data['answer'] in (False, 'raised')
    assert data['unchanged'] is True


@pytest.mark.parametrize('newline', ['\n', '\r\n'], ids=['LF', 'CRLF'])
def test_a_put_off_deletion_of_the_path_spelled_otherwise_is_removed_byte_for_byte(newline):
    data = run(LOCKED + AROUND + f'''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
script, kept = scripts_around(put_off(FOO_SPELLED_OTHERWISE), {newline!r})
result = manager.unified_uninstall('comfyui-foo', False)
emit({{'ok': result.result, 'kept': script.read_bytes() == kept}})
''')
    assert data == {'ok': True, 'kept': True}


def test_an_action_that_removes_no_put_off_deletion_does_not_write_the_scripts():
    data = run(LOCKED + AROUND + '''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
script, _ = scripts_around(['comfyui-baz', '#LAZY-DELETE-NODEPACK', str(nodes / 'comfyui-baz')])

def the_file():
    found = os.stat(script)
    return [script.read_bytes(), found.st_ino, found.st_mtime_ns]

before = the_file()
result = manager.unified_uninstall('comfyui-foo', False)
emit({'ok': result.result, 'unchanged': the_file() == before})
''')
    assert data == {'ok': True, 'unchanged': True}


@locked_by_permissions
def test_a_replacement_installed_after_a_put_off_uninstall_survives_the_restart(monkeypatch):
    data = run(LOCKED + '''
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
locked(folder)
uninstall = manager.unified_uninstall('comfyui-foo', False)
folder.chmod(0o755)
registry_api()
reinstall = asyncio.run(manager.reinstall_by_id('comfyui-foo', '1.0.1'))
emit({'uninstall': uninstall.result, 'reinstall': reinstall.result, 'reserved': reserved(), 'folder': str(folder), **restart_data()})
''')
    assert [data['uninstall'], data['reinstall'], data['reserved']] == [False, True, []]

    assert restart(monkeypatch, data) == []
    assert Path(data['folder'], '.tracking').exists()


@locked_by_permissions
def test_a_deletion_that_fails_again_is_put_off_again():
    data = run(LOCKED + '''
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
locked(folder)
first = manager.unified_uninstall('comfyui-foo', False)
second = manager.unified_uninstall('comfyui-foo', False)
folder.chmod(0o755)
emit({'results': [first.result, second.result], 'reserved': reserved(), 'folder': str(folder)})
''')
    assert data['results'] == [False, False]
    assert data['reserved'] == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', data['folder']]]


@pytest.mark.parametrize('gone, answer', [(['1_0_0', '0_9_0'], ['skip', True, 'Not installed']), (['0_9_0'], ['uninstall', True, None])],
                         ids=['all of them', 'one of them'])
def test_an_uninstall_puts_off_no_deletion_of_a_disabled_version_whose_folder_is_gone(gone, answer):
    data = run(LOCKED + f'''
for version in ('1.0.0', '0.9.0'):
    pack(f'.disabled/comfyui-foo@{{version.replace(".", "_")}}', 'comfyui-foo', version=version, tracking=True)
reload()
for name in {gone!r}:
    __import__('shutil').rmtree(nodes / '.disabled' / f'comfyui-foo@{{name}}')
result = manager.unified_uninstall('comfyui-foo', False)
emit({{'answer': [result.action, result.result, result.msg], 'reserved': reserved(), 'left': listing()}})
''')
    assert data == {'answer': answer, 'reserved': [], 'left': []}


def test_a_put_off_deletion_whose_folder_is_gone_is_no_error_of_the_restart(monkeypatch, tmp_path):
    nodes = tmp_path / 'custom_nodes'
    (nodes / '.disabled').mkdir(parents=True)
    script = tmp_path / 'install-scripts.txt'
    script.write_text(f"{['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(nodes / '.disabled' / 'comfyui-foo@1_0_0')]}\n", encoding='utf-8')
    said = []
    monkeypatch.setattr(logging, 'info', said.append)

    assert restart(monkeypatch, {'nodes': str(nodes), 'script': str(script)}) == []
    assert f"## ComfyUI-Manager: SKIP-DELETE => '{nodes / '.disabled' / 'comfyui-foo@1_0_0'}' (already deleted)" in said


HELD = '''
def put_off_by_a_held_file(node_id):
    delete = core.manager_util.force_rmtree

    def held(path):
        raise PermissionError(13, 'The process cannot access the file because it is being used by another process', path)

    core.manager_util.force_rmtree = held
    try:
        return manager.unified_uninstall(node_id, False)
    finally:
        core.manager_util.force_rmtree = delete
'''

NIGHTLY = "subprocess.run(['git', 'clone', '-q', origin('ComfyUI-Foo'), str(nodes / 'comfyui-foo')], check=True)"
REGISTRY_VERSION = "pack('comfyui-foo', 'comfyui-foo', tracking=True)\nregistry_api()"
KEPT = {
    'install that is a skip': (REGISTRY_VERSION, "asyncio.run(manager.install_by_id('comfyui-foo'))", ['skip', True]),
    'update of a registry version that is up to date': (REGISTRY_VERSION, "manager.unified_update('comfyui-foo')", ['skip', True]),
    'update of the nightly': (NIGHTLY, "manager.unified_update('comfyui-foo', 'nightly')", ['skip', True]),
    'fix': (REGISTRY_VERSION, "manager.unified_fix('comfyui-foo', '1.0.1')", ['fix', True]),
    'install by the git url of the enabled nightly': (NIGHTLY, "asyncio.run(core.gitclone_install(FOO_URL))", ['skip', True]),
    'enable that is a skip': (REGISTRY_VERSION, "manager.unified_enable('comfyui-foo')", ['skip', True]),
    'enable of the enabled version': (REGISTRY_VERSION, "manager.unified_enable('comfyui-foo', '1.0.1')", ['skip', True]),
    'disable that is a skip': ("pack('.disabled/comfyui-foo@1_0_1', 'comfyui-foo', tracking=True)",
                               "manager.unified_disable('comfyui-foo', False)", ['skip', True]),
}


@pytest.mark.parametrize('action', KEPT)
def test_an_action_at_once_that_keeps_the_nodepack_removes_its_deletion_put_off_to_the_restart(action):
    setup, act, answer = KEPT[action]
    data = run_child(ON_DISK + LOCKED + HELD + f'''
{setup}
reload()
uninstall = put_off_by_a_held_file('comfyui-foo')
put_off = reserved()
result = {act}
emit({{'uninstall': [uninstall.result, len(put_off)], 'answer': [result.action, result.result], 'put off': reserved(),
       'kept': (pathlib.Path(put_off[0][2]) / '__init__.py').exists()}})
''')
    assert data == {'uninstall': [False, 1], 'answer': answer, 'put off': [], 'kept': True}


@pytest.mark.parametrize('action', KEPT)
def test_an_action_at_once_that_keeps_the_nodepack_fails_when_its_deletion_put_off_to_the_restart_cannot_be_taken_back(action):
    setup, act, _ = KEPT[action]
    data = run_child(ON_DISK + LOCKED + HELD + HELD_SCRIPTS + f'''
{setup}
reload()
put_off_by_a_held_file('comfyui-foo')
script = pathlib.Path(core.manager_startup_script_path) / 'install-scripts.txt'
before = [script.read_bytes(), on_disk_now()]
os.replace = held
try:
    answer = {act}.result
except OSError:
    answer = 'raised'
emit({{'answer': answer, 'unchanged': [script.read_bytes(), on_disk_now()] == before}})
''')
    assert data['answer'] in (False, 'raised')
    assert data['unchanged'] is True


def test_threads_that_cancel_and_put_off_deletions_at_the_same_time_lose_none_of_their_changes():
    data = run(LOCKED + '''
import threading
script = pathlib.Path(core.manager_startup_script_path) / 'install-scripts.txt'
lost = []
for attempt in range(20):
    canceled = [str(nodes / f'kept-{i}') for i in range(4)]
    put_off = [str(nodes / f'gone-{i}') for i in range(4)]
    for path in canceled:
        core.reserve_script('p', ['#LAZY-DELETE-NODEPACK', path])
    barrier = threading.Barrier(len(canceled) + len(put_off))

    def at_once(change, path):
        barrier.wait()
        change(path)

    threads = [threading.Thread(target=at_once, args=(core.cancel_lazy_delete, path)) for path in canceled]
    threads += [threading.Thread(target=at_once, args=(lambda path: core.reserve_script('p', ['#LAZY-DELETE-NODEPACK', path]), path)) for path in put_off]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    if sorted(x[2] for x in reserved()) != sorted(put_off):
        lost.append(attempt)
    script.unlink()
emit({'attempts that lost a change': lost})
''')
    assert data == {'attempts that lost a change': []}


def test_cm_cli_update_all_cancels_the_put_off_deletion_of_every_nodepack_it_keeps():
    data = run(LOCKED + '''
import io, threading, concurrent.futures, traceback, rich.console
names = [f'ComfyUI-Pack{i}' for i in range(4)]
folders = [pack(name, git_url=f'https://github.com/example/{name}') for name in names]
reload()
manager.repo_update = lambda path, **kwargs: core.ManagedResult('skip').with_msg('Up to date')
out = io.StringIO()
namespace = {'unified_manager': manager, 'threading': threading, 'concurrent': concurrent, 'traceback': traceback,
             'print': rich.console.Console(file=out, width=1000, color_system=None).print, 'cmd_ctx': SimpleNamespace(no_deps=False)}
cm_cli_function('update_node', namespace)
update_parallel = cm_cli_function('update_parallel', namespace)
left = []
for attempt in range(10):
    for name, folder in zip(names, folders):
        core.reserve_script(name, ['#LAZY-DELETE-NODEPACK', str(folder)])
    update_parallel(['all'])
    left += [x[0] for x in reserved()]
emit({'put off after an update': left, 'kept': all(folder.exists() for folder in folders)})
''')
    assert data == {'put off after an update': [], 'kept': True}


@pytest.mark.parametrize('command, spec, said', [
    ('enable_node', 'comfyui-foo', f"[ SKIP ] {'comfyui-foo':50} => Already enabled"),
    ('disable_node', 'comfyui-baz', f"[ SKIP ] {'comfyui-baz':50} => Already disabled"),
], ids=['enable of the enabled nodepack', 'disable of the disabled nodepack'])
def test_cm_cli_enable_or_disable_that_is_a_skip_cancels_the_deletion_put_off_to_the_restart(command, spec, said):
    data = run(LOCKED + f'''
import io, rich.console
pack('comfyui-foo', 'comfyui-foo', tracking=True)
pack('.disabled/comfyui-baz@2_0_0', 'comfyui-baz', version='2.0.0', tracking=True)
reload()
for folder in (nodes / 'comfyui-foo', nodes / '.disabled' / 'comfyui-baz@2_0_0'):
    core.reserve_script('p', ['#LAZY-DELETE-NODEPACK', str(folder)])
out = io.StringIO()
cm_cli_function({command!r}, {{'unified_manager': manager, 'print': rich.console.Console(file=out, width=1000, color_system=None).print}})({spec!r})
emit({{'said': [' '.join(x.split()) for x in out.getvalue().splitlines()], 'put off': [pathlib.Path(x[2]).relative_to(nodes).as_posix() for x in reserved()]}})
''')
    put_off = {'enable_node': ['.disabled/comfyui-baz@2_0_0'], 'disable_node': ['comfyui-foo']}[command]
    assert data == {'said': [' '.join(said.split())], 'put off': put_off}


@pytest.mark.parametrize('command, spec, setup, said, left', [
    ('disable_node', 'comfyui-foo@2.0.0',
     "pack('comfyui-foo', 'comfyui-foo', tracking=True)\npack('.disabled/comfyui-foo@2_0_0', 'comfyui-foo', version='2.0.0', tracking=True)",
     f"[ SKIP ] {'comfyui-foo@2.0.0':50} => Already disabled", ['comfyui-foo', '.disabled/comfyui-foo@2_0_0']),
    ('enable_node', 'comfyui-manager', "pack('comfyui-manager', git_url='https://github.com/example/comfyui-manager')",
     f"[ SKIP ] {'comfyui-manager':50} => Already enabled", ['comfyui-manager']),
], ids=['disable of a disabled version while another one is enabled', 'enable of the enabled Manager'])
def test_cm_cli_enable_or_disable_of_what_is_so_already_changes_nothing(command, spec, setup, said, left):
    data = run(f'''
import io, rich.console
{setup}
reload()
out = io.StringIO()
cm_cli_function({command!r}, {{'unified_manager': manager, 'print': rich.console.Console(file=out, width=1000, color_system=None).print}})({spec!r})
emit({{'said': [' '.join(x.split()) for x in out.getvalue().splitlines()], 'left': listing()}})
''')
    assert data == {'said': [' '.join(said.split())], 'left': left}


UP_TO_DATE = "manager.repo_update = lambda path, **kwargs: core.ManagedResult('skip').with_msg('Up to date')"
CM_CLI_INSTALL = '''
import io, rich.console
said = io.StringIO()
install_node = cm_cli_function('install_node', {'unified_manager': manager, 'core': core, 'asyncio': asyncio, 'git_utils': __import__('git_utils'),
                                                'cmd_ctx': SimpleNamespace(channel='default', mode='cache', no_deps=False),
                                                'print': rich.console.Console(file=said, width=1000, color_system=None).print})
'''
OF_ANOTHER_KIND = {
    'install of the fork': ("asyncio.run(manager.install_by_id('comfyui-foo', 'unknown'))", ['skip', True]),
    'enable of the fork': ("manager.unified_enable('comfyui-foo', 'unknown')", ['skip', True]),
    'update of the fork': ("manager.unified_update('comfyui-foo', 'unknown')", ['skip', True]),
    'cm-cli install of the fork': ("install_node('comfyui-foo@unknown') or SimpleNamespace(action=' '.join(said.getvalue().split()), result=True)",
                                   ['[ SKIP ] comfyui-foo => Already installed', True]),
    'update of the registry version asked as nightly': ("manager.unified_update('comfyui-foo', 'nightly')", ['update', False]),
}


@pytest.mark.parametrize('action', OF_ANOTHER_KIND)
def test_an_action_on_another_kind_of_nodepack_keeps_the_deletion_put_off_of_the_registry_version(action):
    act, answer = OF_ANOTHER_KIND[action]
    data = run_child(ON_DISK + LOCKED + HELD + CM_CLI_INSTALL + f'''
{REGISTRY_VERSION}
a_clone_of_a_fork_named_like_foo()
{UP_TO_DATE}
reload()
uninstall = put_off_by_a_held_file('comfyui-foo')
put_off = reserved()
result = {act}
emit({{'uninstall': [uninstall.result, len(put_off)], 'answer': [result.action, result.result], 'kept': reserved() == put_off}})
''')
    assert data == {'uninstall': [False, 1], 'answer': answer, 'kept': True}


UNKNOWN_KEPT = {
    'install that is a skip': "asyncio.run(manager.install_by_id('ComfyUI-Bar', 'unknown'))",
    'install that names no version': "asyncio.run(manager.install_by_id('ComfyUI-Bar'))",
    'enable that is a skip': "manager.unified_enable('ComfyUI-Bar', 'unknown')",
    'update': "manager.unified_update('ComfyUI-Bar', 'unknown')",
}


@pytest.mark.parametrize('action', UNKNOWN_KEPT)
def test_an_action_at_once_that_keeps_an_unknown_nodepack_removes_its_deletion_put_off_to_the_restart(action):
    data = run(LOCKED + f'''
folder = pack('ComfyUI-Bar', git_url=BAR_URL)
reload()
{UP_TO_DATE}
core.reserve_script('ComfyUI-Bar', ['#LAZY-DELETE-NODEPACK', str(folder)])
result = {UNKNOWN_KEPT[action]}
emit({{'answer': [result.action, result.result], 'put off': reserved(), 'kept': folder.exists()}})
''')
    assert data == {'answer': ['skip', True], 'put off': [], 'kept': True}


def test_a_snapshot_that_names_latest_of_the_installed_version_removes_its_deletion_put_off_to_the_restart():
    data = run_child(ON_DISK + LOCKED + HELD + f'''
import contextlib, io
{REGISTRY_VERSION}
reload()
put_off_by_a_held_file('comfyui-foo')
put_off = reserved()
snapshot = pathlib.Path(tmp) / 'snapshot.json'
snapshot.write_text(json.dumps({{'cnr_custom_nodes': {{'comfyui-foo': 'latest'}}, 'git_custom_nodes': {{}}, 'file_custom_nodes': []}}))
out = io.StringIO()
with contextlib.redirect_stdout(out):
    asyncio.run(core.restore_snapshot(str(snapshot), []))
emit({{'put off before': len(put_off), 'summary': [x for x in out.getvalue().splitlines() if x.startswith('[')], 'put off': reserved()}})
''')
    assert data == {'put off before': 1, 'summary': ['[  SKIPPED  ] comfyui-foo@latest'], 'put off': []}


def test_a_deletion_that_does_not_end_keeps_the_deletion_put_off_before():
    data = run(LOCKED + '''
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(folder)])

class Stopped(BaseException):
    pass

def stopped(path):
    raise Stopped()

core.manager_util.force_rmtree = stopped
try:
    manager.unified_uninstall('comfyui-foo', False)
except Stopped:
    pass
emit({'put off': [x[2] for x in reserved()], 'folder': str(folder)})
''')
    assert data['put off'] == [data['folder']]


AROUND_THE_REWRITE = '''
script = pathlib.Path(core.manager_startup_script_path) / 'install-scripts.txt'
script.parent.mkdir(parents=True, exist_ok=True)
lines = [str(['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(nodes / 'comfyui-foo')]), str(['comfyui-bar', '#LAZY-DELETE-NODEPACK', str(nodes / 'comfyui-bar')])]
script.write_text('\\n'.join(lines) + '\\n')
'''


def test_the_rewrite_of_the_scripts_replaces_the_file_whole_and_keeps_its_mode():
    data = run(LOCKED + AROUND_THE_REWRITE + '''
script.chmod(0o640)
reader = open(script)
try:
    core.cancel_lazy_delete(str(nodes / 'comfyui-foo'))
    raised = False
except PermissionError:
    raised = True
emit({'lines': lines, 'a reader opened before': reader.read().splitlines(), 'after': script.read_text().splitlines(),
      'mode': oct(script.stat().st_mode & 0o777), 'left beside it': sorted(x.name for x in script.parent.iterdir()), 'raised': raised})
''')
    lines = data.pop('lines')
    if os.name == 'nt':
        # Windows replaces no file that another handle holds open: the line stays, and the rewrite fails
        assert data == {'a reader opened before': lines, 'after': lines, 'mode': data['mode'], 'left beside it': ['install-scripts.txt'],
                        'raised': True}
    else:
        assert data == {'a reader opened before': lines, 'after': lines[1:], 'mode': '0o640', 'left beside it': ['install-scripts.txt'],
                        'raised': False}


def test_a_rewrite_of_the_scripts_that_cannot_replace_the_file_fails_and_keeps_the_line():
    data = run(LOCKED + AROUND_THE_REWRITE + '''
def held(src, dst):
    raise PermissionError(13, 'The process cannot access the file because it is being used by another process', dst)

os.replace = held
try:
    core.cancel_lazy_delete(str(nodes / 'comfyui-foo'))
    raised = None
except PermissionError as e:
    raised = e.strerror
emit({'lines': lines, 'raised': raised, 'after': script.read_text().splitlines(), 'left beside it': sorted(x.name for x in script.parent.iterdir())})
''')
    lines = data.pop('lines')
    assert data == {'raised': 'The process cannot access the file because it is being used by another process', 'after': lines,
                    'left beside it': ['install-scripts.txt']}


def test_a_write_that_fails_keeps_the_file_and_leaves_no_temporary_file():
    data = run(LOCKED + AROUND_THE_REWRITE + '''
before = script.read_bytes()

def broken(file):
    file.write('half')
    raise OSError('no space left on device')

try:
    core.write_atomically(str(script), broken)
    raised = None
except OSError as e:
    raised = str(e)
emit({'raised': raised, 'kept': script.read_bytes() == before, 'left beside it': sorted(x.name for x in script.parent.iterdir())})
''')
    assert data == {'raised': 'no space left on device', 'kept': True, 'left beside it': ['install-scripts.txt']}


def test_cm_cli_disable_of_a_named_disabled_version_takes_back_its_put_off_deletion():
    data = run(LOCKED + '''
import io, rich.console
pack('comfyui-foo', 'comfyui-foo', tracking=True)
disabled = pack('.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
reload()
core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(disabled)])
out = io.StringIO()
cm_cli_function('disable_node', {'unified_manager': manager, 'print': rich.console.Console(file=out, width=1000, color_system=None).print})('comfyui-foo@1.0.0')
emit({'said': [' '.join(x.split()) for x in out.getvalue().splitlines()], 'put off': reserved(), 'left': listing()})
''')
    assert data == {'said': [' '.join(f"[ SKIP ] {'comfyui-foo@1.0.0':50} => Already disabled".split())], 'put off': [],
                    'left': ['comfyui-foo', '.disabled/comfyui-foo@1_0_0']}


def test_an_enable_of_a_version_that_is_not_installed_keeps_the_deletion_put_off_of_the_enabled_version():
    data = run_child(ON_DISK + LOCKED + HELD + '''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
uninstall = put_off_by_a_held_file('comfyui-foo')
put_off = reserved()
result = manager.unified_enable('comfyui-foo', '0.9.0')
emit({'answer': [result.action, result.result, result.msg], 'put off': reserved() == put_off != []})
''')
    assert data == {'answer': ['skip', True, 'Not installed'], 'put off': True}


@locked_by_permissions
def test_a_deletion_of_an_unknown_nodepack_that_fails_again_keeps_its_deletion_put_off_to_the_restart():
    data = run(LOCKED + '''
core.time.sleep = lambda seconds: None
folder = pack('ComfyUI-Bar', git_url=BAR_URL)
reload()
core.reserve_script('ComfyUI-Bar', ['#LAZY-DELETE-NODEPACK', str(folder)])
locked(folder)
result = manager.unified_uninstall('ComfyUI-Bar', True)
folder.chmod(0o755)
emit({'answer': [result.action, result.result, result.msg], 'put off': reserved(), 'folder': str(folder)})
''')
    assert data['answer'] == ['uninstall', False, PUT_OFF + data['folder']]
    assert data['put off'] == [['ComfyUI-Bar', '#LAZY-DELETE-NODEPACK', data['folder']]]


def test_an_uninstall_of_an_unknown_nodepack_with_a_held_file_is_put_off_to_the_restart(monkeypatch):
    data = run(LOCKED + '''
import shutil
core.time.sleep = lambda seconds: None
folder = pack('ComfyUI-Bar', git_url=BAR_URL)
reload()
delete = shutil.rmtree

def held(path, *args, **kwargs):
    if pathlib.Path(path) == folder:
        (folder / '.git' / 'HEAD').unlink(missing_ok=True)
        raise PermissionError(13, 'The process cannot access the file because it is being used by another process', str(folder / '__init__.py'))
    return delete(path, *args, **kwargs)

shutil.rmtree = held
try:
    result = manager.unified_uninstall('ComfyUI-Bar', True)
    answer = [result.action, result.result, result.msg]
except OSError as e:
    answer = [type(e).__name__]
shutil.rmtree = delete
emit({'answer': answer, 'put off': reserved(), 'kept': manager.unknown_active_nodes.get('ComfyUI-Bar') is not None, 'folder': str(folder),
      **restart_data()})
''')
    assert data['answer'] == ['uninstall', False, PUT_OFF + data['folder']]
    assert data['put off'] == [['ComfyUI-Bar', '#LAZY-DELETE-NODEPACK', data['folder']]]
    assert data['kept'] is True

    assert restart(monkeypatch, data) == []
    assert not Path(data['folder']).exists()


@locked_by_permissions
def test_an_install_scripts_file_that_cannot_be_read_does_not_stop_an_action_at_once():
    data = run(LOCKED + AROUND + '''
said = []
logging.warning = said.append
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
script, _ = scripts_around(put_off(folder))
script.chmod(0)
result = manager.unified_uninstall('comfyui-foo', False)
script.chmod(0o644)
emit({'answer': [result.action, result.result, result.msg], 'folder': folder.exists(), 'said': [x for x in said if 'install-scripts.txt' in x]})
''')
    assert data['answer'] == ['uninstall', True, None]
    assert data['folder'] is False
    assert len(data['said']) == 1


links_need_a_privilege_on_windows = pytest.mark.skipif(os.name == 'nt', reason='a symbolic link needs a privilege on Windows')


@links_need_a_privilege_on_windows
@pytest.mark.parametrize('setup, real, node_id, unknown', [
    ("pack('real-foo', 'comfyui-foo', tracking=True)", 'real-foo', 'comfyui-foo', False),
    ("pack('real-bar', git_url=BAR_URL)", 'real-bar', 'ComfyUI-Bar', True),
], ids=['a registry nodepack', 'an unknown nodepack'])
def test_an_uninstall_of_a_nodepack_whose_folder_is_a_link_removes_the_link_and_leaves_its_target(setup, real, node_id, unknown):
    data = run(LOCKED + f'''
import shutil
{setup}
target = pathlib.Path(tmp) / 'elsewhere' / {node_id!r}
target.parent.mkdir()
shutil.move(str(nodes / {real!r}), str(target))
(nodes / {node_id!r}).symlink_to(target, target_is_directory=True)
before = sorted(path.name for path in target.iterdir())
reload()
result = manager.unified_uninstall({node_id!r}, {unknown})
emit({{'answer': [result.result, result.msg], 'link': os.path.lexists(nodes / {node_id!r}), 'target kept': sorted(path.name for path in target.iterdir()) == before,
       'put off': reserved()}})
''')
    assert data == {'answer': [True, None], 'link': False, 'target kept': True, 'put off': []}


@links_need_a_privilege_on_windows
@pytest.mark.parametrize('dangling', [False, True], ids=['to a folder', 'to nothing'])
def test_the_start_deletes_a_link_whose_deletion_was_put_off_and_leaves_its_target(monkeypatch, tmp_path, dangling):
    nodes = tmp_path / 'custom_nodes'
    nodes.mkdir()
    target = tmp_path / 'elsewhere' / 'comfyui-foo'
    target.mkdir(parents=True)
    (target / '__init__.py').write_text('')
    link = nodes / 'comfyui-foo'
    link.symlink_to(tmp_path / 'gone' if dangling else target, target_is_directory=True)
    script = tmp_path / 'install-scripts.txt'
    script.write_text(repr(['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(link)]) + '\n', encoding='utf-8')

    startup = startup_functions(lambda name, module: monkeypatch.setitem(sys.modules, name, module),
                                script_list_path=str(script), shutil=shutil, platform=platform, subprocess=subprocess, script_executed=False,
                                folder_paths=types.SimpleNamespace(get_folder_paths=lambda name: [str(nodes)]))
    startup['execute_startup_script']()

    assert (os.path.lexists(link), sorted(path.name for path in target.iterdir()), script.exists()) == (False, ['__init__.py'], False)


class AFullDisk:
    def __init__(self, file):
        self.file = file

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.file.close()

    def writelines(self, lines):
        raise OSError(28, 'No space left on device')


@pytest.mark.parametrize('put_off, fails', [(False, 'remove'), (True, 'write')], ids=['nothing is put off and the list cannot be removed',
                                                                                   'a deletion is put off and the list cannot be written'])
def test_a_start_whose_list_of_put_off_deletions_cannot_be_rewritten_goes_on_keeps_the_list_and_does_not_restart(monkeypatch, tmp_path, put_off, fails):
    nodes = tmp_path / 'custom_nodes'
    gone, held = nodes / 'comfyui-old', nodes / 'ComfyUI-Bar'
    for folder in (gone, held):
        folder.mkdir(parents=True)
        (folder / '__init__.py').write_text('')
    script = tmp_path / 'install-scripts.txt'
    script.write_text(repr(['comfyui-old', '#LAZY-DELETE-NODEPACK', str(gone)]) + '\n'
                      + (repr(['ComfyUI-Bar', '#LAZY-DELETE-NODEPACK', str(held)]) + '\n' if put_off else ''), encoding='utf-8')
    before = script.read_text(encoding='utf-8')

    def force_rmtree(path):
        if path == str(held):
            raise PermissionError(13, 'The process cannot access the file because it is being used by another process', path)
        shutil.rmtree(path)

    remove, real_open = os.remove, open
    if fails == 'remove':
        monkeypatch.setattr(os, 'remove', lambda path: (_ for _ in ()).throw(PermissionError(13, 'Permission denied', path))
                            if str(path) == str(script) else remove(path))

    def full_disk(path, mode='r', *args, **kwargs):
        file = real_open(path, mode, *args, **kwargs)
        return AFullDisk(file) if fails == 'write' and 'w' in mode else file

    startup = startup_functions(lambda name, module: monkeypatch.setitem(sys.modules, name, module),
                                script_list_path=str(script), shutil=shutil, platform=platform, subprocess=subprocess, script_executed=False,
                                manager_util=types.SimpleNamespace(force_rmtree=force_rmtree), open=full_disk,
                                folder_paths=types.SimpleNamespace(get_folder_paths=lambda name: [str(nodes)]))
    errors = []
    monkeypatch.setattr(logging, 'error', errors.append)
    startup['execute_startup_script']()

    assert (gone.exists(), script.read_text(encoding='utf-8') == before, startup['script_executed']) == (False, True, False)
    assert [x for x in errors if str(script) in x and 'could not be rewritten, so the next start reads it as it is' in x] != []


def test_a_put_off_deletion_that_fails_again_at_the_start_stays_put_off_for_the_next_start(monkeypatch, tmp_path):
    nodes = tmp_path / 'custom_nodes'
    held, other = nodes / 'ComfyUI-Bar', nodes / 'comfyui-old'
    for folder in (held, other):
        folder.mkdir(parents=True)
        (folder / '__init__.py').write_text('')
    script = tmp_path / 'install-scripts.txt'
    kept = repr(['ComfyUI-Bar', '#LAZY-DELETE-NODEPACK', str(held)]) + '\n'
    script.write_text(kept + repr(['comfyui-old', '#LAZY-DELETE-NODEPACK', str(other)]) + '\n'
                      + repr(['comfyui-gone', '#LAZY-DELETE-NODEPACK', str(nodes / 'comfyui-gone')]) + '\n'
                      + repr(['ComfyUI-Bar again', '#LAZY-DELETE-NODEPACK', str(held)]) + '\n', encoding='utf-8')

    holder = {'there': True}

    def force_rmtree(path):
        if path == str(held) and holder['there']:
            raise PermissionError(13, 'The process cannot access the file because it is being used by another process', str(held / '__init__.py'))
        shutil.rmtree(path)

    starts = []
    for holder['there'] in (True, True, False):
        startup = startup_functions(lambda name, module: monkeypatch.setitem(sys.modules, name, module),
                                    script_list_path=str(script), shutil=shutil, platform=platform, subprocess=subprocess, script_executed=False,
                                    manager_util=types.SimpleNamespace(force_rmtree=force_rmtree),
                                    folder_paths=types.SimpleNamespace(get_folder_paths=lambda name: [str(nodes)]))
        startup['execute_startup_script']()
        starts.append([script.read_text(encoding='utf-8') if script.exists() else None, startup['script_executed'],
                       sorted(x.name for x in nodes.iterdir())])

    assert starts == [[kept, True, ['ComfyUI-Bar']], [kept, False, ['ComfyUI-Bar']], [None, True, []]]
