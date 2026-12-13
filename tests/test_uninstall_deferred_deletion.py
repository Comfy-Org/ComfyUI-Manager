import ast
import asyncio
import concurrent.futures
import io
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import threading
import traceback
import types
from pathlib import Path

import pytest
import rich.console

from test_check_update_server import ended, listed, reports  # noqa: F401 -- fixtures
from test_invalid_installation import (apply_reserved, cm_cli_function, core, custom_nodes, listing, pack,  # noqa: F401 -- fixtures
                                       git_clone_stand_in, registry_api, registry_with_every_version, reload, reservations, run_glob_worker,
                                       update_all, update_all_queue)
from test_version_switch_old_files import startup_functions
from test_reserved_actions import FOO_URL, git_url_route, post, registry_versions, reserve
from _install_flags_testutil import import_reader

locked_by_permissions = pytest.mark.skipif(
    os.name == 'nt' or sys.platform == 'darwin' or (hasattr(os, 'geteuid') and os.geteuid() == 0),
    reason="needs a folder that its own permissions keep from being emptied and moved, as Linux does for a user who is not root")
held_open_on_windows = pytest.mark.skipif(os.name != 'nt', reason="needs Windows, which refuses to delete a file that is open or to move its folder")

PUT_OFF = 'Removal has not completed. Scheduled for deletion upon restart: '


@pytest.fixture
def scheduled(core, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(core.context, 'manager_startup_script_path', str(tmp_path / 'startup-scripts'))
    monkeypatch.setattr(core.time, 'sleep', lambda seconds: None)
    return tmp_path / 'startup-scripts' / 'install-scripts.txt'


def reserved(scheduled):
    return [ast.literal_eval(line) for line in scheduled.read_text().splitlines()] if scheduled.exists() else []


def locked(folder):
    (folder / 'nodes.py').write_text('')
    folder.chmod(0o555)


def unlock(custom_nodes):  # noqa: F811
    for path in [custom_nodes, *custom_nodes.rglob('*')]:
        if path.is_dir():
            path.chmod(0o755)


def restart(monkeypatch, scheduled, custom_nodes, result_path=None):  # noqa: F811
    startup = startup_functions(lambda name, module: monkeypatch.setitem(sys.modules, name, module),
                                script_list_path=str(scheduled), shutil=shutil, platform=platform, subprocess=subprocess,
                                folder_paths=types.SimpleNamespace(get_folder_paths=lambda name: [str(custom_nodes)]),
                                **({'reserved_actions_result_path': result_path} if result_path else {}))
    errors = []
    monkeypatch.setattr(logging, 'error', errors.append)
    startup['execute_startup_script']()
    return errors


def scripts_around(scheduled, custom_nodes, pending):  # noqa: F811
    scheduled.parent.mkdir(parents=True, exist_ok=True)
    others = [str([str(custom_nodes / 'comfyui-bar'), '#LAZY-INSTALL-SCRIPT', sys.executable]), '',
              str([str(custom_nodes / 'comfyui-bar'), sys.executable, '-m', 'pip', 'install', 'bar']),
              str(['comfyui-foo', '#LAZY-DELETE-NODEPACK']), 'not a script']
    scheduled.write_text('\n'.join(others[:2] + [str(pending)] + others[2:]) + '\n', encoding='utf-8')
    kept = scheduled.with_name('kept.txt')
    kept.write_text('\n'.join(others) + '\n', encoding='utf-8')
    return kept


def spelled_otherwise(folder):
    return os.path.join(str(folder.parent), '.', folder.name)


@locked_by_permissions
def test_uninstall_that_is_put_off_to_the_restart_does_not_report_the_nodepack_as_removed(core, custom_nodes,  # noqa: F811
                                                                                           monkeypatch, scheduled):
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)
    locked(folder)
    try:
        result = manager.unified_uninstall('comfyui-foo', False)
    finally:
        unlock(custom_nodes)

    assert result.result is False
    assert result.msg == PUT_OFF + str(folder)
    assert manager.active_nodes.get('comfyui-foo') == ('1.0.1', str(folder))
    assert reserved(scheduled) == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(folder)]]
    assert sorted(x.name for x in folder.iterdir()) == ['.tracking', '__init__.py', 'nodes.py', 'pyproject.toml']

    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert not folder.exists()


@locked_by_permissions
@pytest.mark.parametrize('folder_name', ['comfyui-foo', '.disabled/comfyui-foo@1_0_0'])
def test_the_restart_deletes_what_an_uninstall_moved_to_the_trash_and_keeps_the_replacement(core, custom_nodes,  # noqa: F811
                                                                                             monkeypatch, scheduled,
                                                                                             folder_name):
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    folder = custom_nodes / folder_name
    if not folder.exists():
        pack(folder, 'comfyui-foo', version='1.0.0', tracking=True)
    manager = reload(core)
    (folder / 'sub').mkdir()
    locked(folder / 'sub')
    try:
        result = manager.unified_uninstall('comfyui-foo', False)
    finally:
        unlock(custom_nodes)

    assert result.result is True
    assert not folder.exists()
    trash, = custom_nodes.glob('.disabled/.trash/*')
    assert reserved(scheduled) == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(trash)]]

    registry_api(monkeypatch, core)
    install = asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1'))
    assert install.result is True
    assert manager.execute_install_script.called

    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert listing(custom_nodes) == ['comfyui-foo', '.disabled/.trash']
    assert (custom_nodes / 'comfyui-foo/__init__.py').exists()


@locked_by_permissions
def test_uninstall_removes_the_versions_it_deleted_and_keeps_the_one_put_off_to_the_restart(core, custom_nodes,  # noqa: F811
                                                                                          scheduled):
    enabled = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    disabled = pack(custom_nodes / '.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
    manager = reload(core)
    locked(enabled)
    try:
        result = manager.unified_uninstall('comfyui-foo', False)
    finally:
        unlock(custom_nodes)

    assert result.result is False
    assert manager.active_nodes.get('comfyui-foo') == ('1.0.1', str(enabled))
    assert not disabled.exists()
    assert not manager.cnr_inactive_nodes.get('comfyui-foo')
    assert [x[2] for x in reserved(scheduled)] == [str(enabled)]


@locked_by_permissions
def test_uninstall_keeps_the_disabled_versions_put_off_to_the_restart(core, custom_nodes, monkeypatch, scheduled):  # noqa: F811
    enabled = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    version = pack(custom_nodes / '.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
    nightly = pack(custom_nodes / '.disabled/comfyui-foo@nightly', git_url='https://github.com/example/ComfyUI-Foo')
    manager = reload(core)
    locked(version)
    locked(nightly)
    try:
        result = manager.unified_uninstall('comfyui-foo', False)
    finally:
        unlock(custom_nodes)

    assert result.result is False
    assert result.msg == PUT_OFF + f'{nightly}, {version}'
    assert not enabled.exists()
    assert manager.active_nodes.get('comfyui-foo') is None
    assert manager.cnr_inactive_nodes.get('comfyui-foo') == {'1.0.0': str(version)}
    assert manager.nightly_inactive_nodes.get('comfyui-foo') == str(nightly)
    assert [x[2] for x in reserved(scheduled)] == [str(nightly), str(version)]

    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert not nightly.exists()
    assert not version.exists()


def test_an_uninstall_that_deletes_the_folder_leaves_the_reinstall_to_run_its_installation_script(core, custom_nodes,  # noqa: F811
                                                                                                  monkeypatch, scheduled):
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)

    result = manager.unified_uninstall('comfyui-foo', False)
    assert [result.result, folder.exists(), manager.active_nodes.get('comfyui-foo'), reserved(scheduled)] == [True, False, None, []]

    registry_api(monkeypatch, core)
    assert asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1')).result is True
    assert manager.execute_install_script.call_count == 1
    assert asyncio.run(manager.reinstall_by_id('comfyui-foo', '1.0.1')).result is True
    assert manager.execute_install_script.call_count == 2
    assert core.manager_downloader.download_url.call_count == 2


@locked_by_permissions
def test_cm_cli_tells_that_the_deletion_is_put_off_to_the_restart(core, custom_nodes, scheduled):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)
    locked(folder)
    out = io.StringIO()
    uninstall_node = cm_cli_function('uninstall_node', {
        'unified_manager': manager, 'print': rich.console.Console(file=out, width=1000, color_system=None).print})
    try:
        uninstall_node('comfyui-foo')
    finally:
        unlock(custom_nodes)

    assert [x.strip() for x in out.getvalue().splitlines()] == ["ERROR: An error occurred while uninstalling 'comfyui-foo'.", PUT_OFF + str(folder)]


@locked_by_permissions
@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('deleted', [True, False], ids=['the same start deletes the folder', 'the folder stays'])
def test_a_reserved_uninstall_whose_deletion_the_apply_puts_off_is_reported_as_what_the_same_start_did(core, custom_nodes, reservations,  # noqa: F811
                                                                                                       monkeypatch, scheduled, deleted):
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    reservations.request('comfyui-foo', reservations.Plan('uninstall', {'id': 'comfyui-foo', 'is_unknown': False}))
    locked(folder)
    try:
        code, said, results = apply_reserved(core)
        if deleted:
            unlock(custom_nodes)
        restart(monkeypatch, scheduled, custom_nodes, reservations.result_path())
    finally:
        unlock(custom_nodes)

    assert (code, results) == (1, {'comfyui-foo': {'kind': 'uninstall', 'status': 'error', 'msg': PUT_OFF + str(folder)}})
    report = json.loads(Path(reservations.result_path()).read_text(encoding='utf-8'))['results']
    if deleted:
        assert (report, folder.exists(), scheduled.exists()) == ({'comfyui-foo': {'kind': 'uninstall', 'status': 'success', 'msg': ''}}, False, False)
    else:
        assert (report, folder.exists()) == (results, True)
        assert reserved(scheduled) == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(folder), 'comfyui-foo']]


@held_open_on_windows
def test_uninstall_of_a_nodepack_with_an_open_file_is_put_off_to_the_restart(core, custom_nodes, monkeypatch,  # noqa: F811
                                                                              scheduled):
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)
    with open(folder / '__init__.py'):
        result = manager.unified_uninstall('comfyui-foo', False)

        assert result.result is False
        assert result.msg == PUT_OFF + str(folder)
        assert manager.active_nodes.get('comfyui-foo') == ('1.0.1', str(folder))
        assert reserved(scheduled) == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(folder)]]
        assert (folder / '__init__.py').exists()
        assert not list(custom_nodes.glob('.disabled/.trash/*'))

    assert manager.unified_uninstall('comfyui-foo', False).result is True
    assert reserved(scheduled) == []
    pack(folder, 'comfyui-foo', tracking=True)

    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert (folder / '__init__.py').exists()


@locked_by_permissions
def test_an_uninstall_that_deletes_the_folder_later_cancels_its_deletion_at_the_restart(core, custom_nodes,  # noqa: F811
                                                                                        monkeypatch, scheduled):
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)
    locked(folder)
    try:
        first = manager.unified_uninstall('comfyui-foo', False)
    finally:
        unlock(custom_nodes)
    second = manager.unified_uninstall('comfyui-foo', False)
    registry_api(monkeypatch, core)
    install = asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1'))

    assert [first.result, second.result] == [False, True]
    assert reserved(scheduled) == []
    assert install.result is True
    assert manager.execute_install_script.called

    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert (folder / '__init__.py').exists()


def test_an_uninstall_that_cancels_a_deletion_put_off_to_the_restart_keeps_the_other_lines_of_the_scripts(core, custom_nodes,  # noqa: F811
                                                                                                         scheduled):
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)
    kept = scripts_around(scheduled, custom_nodes, ['comfyui-foo', '#LAZY-DELETE-NODEPACK', spelled_otherwise(folder)])

    assert manager.unified_uninstall('comfyui-foo', False).result is True
    assert not folder.exists()
    assert scheduled.read_bytes() == kept.read_bytes()


def test_an_uninstall_that_cancels_no_deletion_does_not_write_the_scripts(core, custom_nodes, scheduled):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)
    scripts_around(scheduled, custom_nodes, ['comfyui-baz', '#LAZY-DELETE-NODEPACK', str(custom_nodes / 'comfyui-baz')])

    def the_file():
        found = scheduled.stat()
        return [scheduled.read_bytes(), found.st_ino, found.st_mtime_ns]

    before = the_file()

    assert manager.unified_uninstall('comfyui-foo', False).result is True
    assert not folder.exists()
    assert the_file() == before


@locked_by_permissions
def test_a_reinstall_that_replaces_a_disabled_version_put_off_to_the_restart_cancels_its_deletion(core, custom_nodes,  # noqa: F811
                                                                                                  monkeypatch, scheduled):
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    disabled = pack(custom_nodes / '.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
    manager = reload(core)
    locked(disabled)
    try:
        manager.unified_uninstall('comfyui-foo', False)
    finally:
        unlock(custom_nodes)
    registry_with_every_version(monkeypatch, core)

    assert asyncio.run(manager.reinstall_by_id('comfyui-foo', '1.0.0')).result is True
    assert reserved(scheduled) == []
    assert manager.unified_disable('comfyui-foo', False).result is True
    assert reserved(scheduled) == []

    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert (disabled / '__init__.py').exists()




@locked_by_permissions
def test_a_reinstall_once_the_folder_could_be_deleted_is_kept_by_the_restart(core, custom_nodes, monkeypatch, scheduled):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
    manager = reload(core)
    locked(folder)
    try:
        assert manager.unified_uninstall('comfyui-foo', False).result is False
    finally:
        unlock(custom_nodes)
    registry_with_every_version(monkeypatch, core)

    assert asyncio.run(manager.reinstall_by_id('comfyui-foo', '1.0.1')).result is True
    assert reserved(scheduled) == []

    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert 'version = "1.0.1"' in (folder / 'pyproject.toml').read_text()


@locked_by_permissions
@pytest.mark.parametrize('kind', ['install-1.0.0', 'reinstall'], ids=['a version switch', 'a reinstall'])
def test_what_a_ui_reserved_after_a_cm_cli_uninstall_was_put_off_is_kept_by_the_start(core, custom_nodes, reservations,  # noqa: F811
                                                                                     monkeypatch, scheduled, kind):
    from test_reserved_actions import reserve, registry_versions
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)
    manager = reload(core)
    locked(folder)
    try:
        assert manager.unified_uninstall('comfyui-foo', False).result is False
    finally:
        unlock(custom_nodes)
    registry_versions(monkeypatch, core)
    assert reserve(core, monkeypatch, kind)[0] == 'success'

    code, said, results = apply_reserved(core, monkeypatch)
    assert (code, results['comfyui-foo']['status']) == (0, 'success')
    assert reserved(scheduled) == []

    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert 'version = "1.0.0"' in (folder / 'pyproject.toml').read_text() if kind.startswith('install') else (folder / '.tracking').exists()


def test_an_enable_into_a_folder_whose_deletion_was_put_off_cancels_the_deletion(core, custom_nodes, scheduled):  # noqa: F811
    pack(custom_nodes / '.disabled/comfyui-foo@1_0_1', 'comfyui-foo', tracking=True)
    manager = reload(core)
    kept = scripts_around(scheduled, custom_nodes, ['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(custom_nodes / 'comfyui-foo')])

    assert manager.unified_enable('comfyui-foo').result is True
    assert scheduled.read_bytes() == kept.read_bytes()


def test_a_line_the_cancel_cannot_read_is_kept_as_it_was(core, custom_nodes, scheduled):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)
    scheduled.parent.mkdir(parents=True, exist_ok=True)
    others = [b'\xff\xfe not text\n', b'[' * 2000 + b'\n', b"['comfyui-bar', '#LAZY-DELETE-NODEPACK', 'elsewhere']\r\n"]
    scheduled.write_bytes(others[0] + str(['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(folder)]).encode() + b'\n' + b''.join(others[1:]))

    assert manager.unified_uninstall('comfyui-foo', False).result is True
    assert scheduled.read_bytes() == b''.join(others)


def test_an_uninstall_of_an_unknown_nodepack_cancels_a_deletion_of_its_folder(core, custom_nodes, scheduled):  # noqa: F811
    folder = pack(custom_nodes / 'ComfyUI-Bar', git_url='https://github.com/example/ComfyUI-Bar')
    manager = reload(core)
    kept = scripts_around(scheduled, custom_nodes, ['ComfyUI-Bar', '#LAZY-DELETE-NODEPACK', str(folder)])

    assert manager.unified_uninstall('ComfyUI-Bar', True).result is True
    assert scheduled.read_bytes() == kept.read_bytes()


@pytest.mark.parametrize('folder, install', [
    ('comfyui-foo', lambda tree, manager: asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1'))),
    ('comfyui-foo', lambda tree, manager: asyncio.run(manager.install_by_id('comfyui-foo', 'nightly'))),
], ids=['a registry version', 'a nightly'])
def test_an_install_into_a_folder_whose_deletion_was_put_off_cancels_the_deletion(core, custom_nodes, monkeypatch, scheduled,  # noqa: F811
                                                                                  folder, install):
    registry_api(monkeypatch, core)
    git_clone_stand_in(monkeypatch, core)
    manager = reload(core)
    kept = scripts_around(scheduled, custom_nodes, ['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(custom_nodes / folder)])

    assert install(core, manager).result is True
    assert (custom_nodes / folder / '__init__.py').exists()
    assert scheduled.read_bytes() == kept.read_bytes()


@pytest.mark.parametrize('core', ['glob'], indirect=True)
def test_an_install_by_git_url_into_a_folder_whose_deletion_was_put_off_cancels_the_deletion(core, custom_nodes, monkeypatch, scheduled):  # noqa: F811
    git_clone_stand_in(monkeypatch, core)
    reload(core)
    kept = scripts_around(scheduled, custom_nodes, ['ComfyUI-Other', '#LAZY-DELETE-NODEPACK', str(custom_nodes / 'ComfyUI-Other')])

    assert asyncio.run(core.gitclone_install('https://github.com/someone/ComfyUI-Other')).result is True
    assert (custom_nodes / 'ComfyUI-Other/__init__.py').exists()
    assert scheduled.read_bytes() == kept.read_bytes()


@pytest.mark.parametrize('name, made_with, to', [
    ('comfyui-foo', {'project_name': 'comfyui-foo', 'tracking': True}, '.disabled/comfyui-foo@1_0_1'),
    ('ComfyUI-Bar', {'git_url': 'https://github.com/example/ComfyUI-Bar'}, '.disabled/ComfyUI-Bar'),
], ids=['a registry version', 'a git clone that no list knows'])
def test_a_disable_into_a_folder_whose_deletion_was_put_off_cancels_the_deletion(core, custom_nodes, scheduled, name, made_with, to):  # noqa: F811
    pack(custom_nodes / name, **made_with)
    manager = reload(core)
    kept = scripts_around(scheduled, custom_nodes, [name, '#LAZY-DELETE-NODEPACK', str(custom_nodes / to)])

    assert manager.unified_disable(name, 'project_name' not in made_with).result is True
    assert (custom_nodes / to / '__init__.py').exists()
    assert scheduled.read_bytes() == kept.read_bytes()


@pytest.mark.parametrize('enabled, answer', [(False, (True, 'skip', 'Not installed')), (True, (True, 'uninstall', None))],
                         ids=['only the gone version', 'beside the enabled version'])
def test_an_uninstall_of_a_nodepack_whose_disabled_versions_are_gone_since_the_scan_puts_nothing_off(core, custom_nodes, scheduled,  # noqa: F811
                                                                                                      enabled, answer):
    if enabled:
        pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)
    folder = pack(custom_nodes / '.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
    manager = reload(core)
    shutil.rmtree(folder)

    res = manager.unified_uninstall('comfyui-foo', False)

    assert ((res.result, res.action, res.msg), reserved(scheduled), listing(custom_nodes)) == (answer, [], [])
    if enabled:
        assert ('comfyui-foo' in manager.active_nodes, 'comfyui-foo' in manager.cnr_inactive_nodes) == (False, False)


def test_the_trash_beside_the_disabled_versions_is_no_nodepack(core, custom_nodes):  # noqa: F811
    pack(custom_nodes / '.disabled/.trash/comfyui-foo_0123abcd', 'comfyui-foo', tracking=True)
    manager = reload(core)

    assert (manager.unknown_inactive_nodes, dict(manager.cnr_inactive_nodes), dict(manager.nightly_inactive_nodes), manager.invalid_installations) == (
        {}, {}, {}, {})


def test_a_line_that_the_manager_cannot_read_is_not_carried_out_by_the_start_either(core, custom_nodes, scheduled, monkeypatch):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    scheduled.parent.mkdir(parents=True, exist_ok=True)
    line = repr(['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(folder)]).encode('utf-8')[:-2] + b"\xff']\n"
    scheduled.write_bytes(line)

    core.cancel_lazy_delete(str(folder))
    restart(monkeypatch, scheduled, custom_nodes)

    assert folder.exists()


def test_a_put_off_deletion_of_a_folder_that_is_gone_is_skipped_quietly(core, custom_nodes, scheduled, monkeypatch, tmp_path):  # noqa: F811
    scheduled.parent.mkdir(parents=True, exist_ok=True)
    scheduled.write_text(repr(['gone', '#LAZY-DELETE-NODEPACK', str(tmp_path / 'elsewhere/gone')]) + '\n')

    assert restart(monkeypatch, scheduled, custom_nodes) == []


@locked_by_permissions
def test_a_deletion_that_fails_again_keeps_its_put_off_line_when_no_trash_can_be_made(core, custom_nodes, scheduled):  # noqa: F811
    folder = pack(custom_nodes / '.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
    manager = reload(core)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(folder)])
    (custom_nodes / '.disabled').chmod(0o555)
    try:
        res = manager.unified_uninstall('comfyui-foo', False)
    finally:
        unlock(custom_nodes)

    assert (res.result, res.msg) == (False, PUT_OFF + str(folder))
    assert reserved(scheduled) == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(folder)]]


@locked_by_permissions
@pytest.mark.parametrize('folder_name', ['ComfyUI-Bar', '.disabled/ComfyUI-Bar'], ids=['enabled', 'disabled'])
def test_an_uninstall_of_an_unknown_nodepack_whose_files_cannot_be_deleted_is_put_off_to_the_restart(core, custom_nodes, scheduled,  # noqa: F811
                                                                                                     monkeypatch, folder_name):
    folder = pack(custom_nodes / folder_name, git_url='https://github.com/example/ComfyUI-Bar')
    manager = reload(core)
    locked(folder)
    try:
        res = manager.unified_uninstall('ComfyUI-Bar', True)
    finally:
        unlock(custom_nodes)

    assert (res.result, res.msg) == (False, PUT_OFF + str(folder))
    assert reserved(scheduled) == [['ComfyUI-Bar', '#LAZY-DELETE-NODEPACK', str(folder)]]
    assert 'ComfyUI-Bar' in (manager.unknown_inactive_nodes if folder_name.startswith('.disabled') else manager.unknown_active_nodes)
    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert not folder.exists()


@locked_by_permissions
@pytest.mark.parametrize('action', ['install', 'update', 'update of a nightly', 'fix', 'enable', 'enable of the version'])
def test_an_action_that_finds_the_nodepack_and_keeps_it_takes_back_its_put_off_deletion(core, custom_nodes, scheduled, monkeypatch, action):  # noqa: F811
    nightly = action == 'update of a nightly'
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=not nightly, git_url='https://github.com/example/ComfyUI-Foo' if nightly else None)
    registry_api(monkeypatch, core)
    manager = reload(core)
    manager.repo_update = lambda path, **kwargs: core.ManagedResult('skip').with_msg('Up to date')
    locked(folder)
    try:
        assert manager.unified_uninstall('comfyui-foo', False).msg == PUT_OFF + str(folder)
    finally:
        unlock(custom_nodes)

    res = {'install': lambda: asyncio.run(manager.install_by_id('comfyui-foo')),
           'update': lambda: manager.unified_update('comfyui-foo'),
           'update of a nightly': lambda: manager.unified_update('comfyui-foo', 'nightly'),
           'fix': lambda: manager.unified_fix('comfyui-foo', '1.0.1'),
           'enable': lambda: manager.unified_enable('comfyui-foo'),
           'enable of the version': lambda: manager.unified_enable('comfyui-foo', '1.0.1')}[action]()

    assert res.result is True
    assert reserved(scheduled) == []
    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert folder.exists()


@locked_by_permissions
@pytest.mark.parametrize('name, made_with, folder, is_unknown', [
    ('comfyui-foo', {'project_name': 'comfyui-foo', 'version': '1.0.0', 'tracking': True}, '.disabled/comfyui-foo@1_0_0', False),
    ('ComfyUI-Bar', {'git_url': 'https://github.com/example/ComfyUI-Bar'}, '.disabled/ComfyUI-Bar', True),
], ids=['a registry version', 'a git clone that no list knows'])
def test_a_disable_that_finds_the_nodepack_disabled_takes_back_its_put_off_deletion(core, custom_nodes, scheduled, monkeypatch,  # noqa: F811
                                                                                    name, made_with, folder, is_unknown):
    disabled = pack(custom_nodes / folder, **made_with)
    manager = reload(core)
    if is_unknown:
        core.reserve_script(name, ['#LAZY-DELETE-NODEPACK', str(disabled)])
    else:
        locked(disabled)
        try:
            assert manager.unified_uninstall(name, is_unknown).msg == PUT_OFF + str(disabled)
        finally:
            unlock(custom_nodes)

    res = manager.unified_disable(name, is_unknown)

    assert (res.result, res.action, res.msg) == (True, 'skip', 'Already disabled')
    assert reserved(scheduled) == []
    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert disabled.exists()


@pytest.mark.parametrize('kind, asked', [('enable', ('comfyui-foo', '2.0.0')), ('disable', ('comfyui-baz', False))], ids=['enable', 'disable'])
def test_an_action_that_finds_nothing_to_keep_leaves_the_put_off_deletions_alone(core, custom_nodes, scheduled, kind, asked):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    gone = custom_nodes / '.disabled/comfyui-foo@1_0_0'
    manager = reload(core)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(custom_nodes / 'comfyui-foo')])
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(gone)])
    before = scheduled.read_bytes()
    res = manager.unified_disable(*asked) if kind == 'disable' else manager.unified_enable(*asked)

    assert (res.result, res.action, res.msg) == (True, 'skip', 'Not installed')
    assert scheduled.read_bytes() == before


@locked_by_permissions
@locked_by_permissions
def test_a_disable_fails_with_nothing_moved_when_the_put_off_deletions_cannot_be_read(core, custom_nodes, scheduled):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(custom_nodes / '.disabled/comfyui-foo@1_0_1')])
    scheduled.chmod(0)
    try:
        with pytest.raises(PermissionError):
            manager.unified_disable('comfyui-foo', False)
    finally:
        scheduled.chmod(0o644)

    assert listing(custom_nodes) == ['comfyui-foo']


def test_a_cancel_of_a_put_off_deletion_writes_through_a_temporary_file_of_its_own(core, custom_nodes, scheduled):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)
    kept = scripts_around(scheduled, custom_nodes, ['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(custom_nodes / '.disabled/comfyui-foo@1_0_1')])
    (scheduled.parent / 'install-scripts.txt.tmp').mkdir()

    assert manager.unified_disable('comfyui-foo', False).result is True
    assert scheduled.read_bytes() == kept.read_bytes()
    assert sorted(x.name for x in scheduled.parent.iterdir()) == ['install-scripts.txt', 'install-scripts.txt.tmp', 'kept.txt']
    assert folder.parent.joinpath('.disabled/comfyui-foo@1_0_1').exists()


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_cm_cli_update_of_several_nodepacks_takes_back_the_put_off_deletion_of_each(core, custom_nodes, scheduled, monkeypatch):  # noqa: F811
    folders = [pack(custom_nodes / f'comfyui-n{i}', git_url=f'https://github.com/example/comfyui-n{i}') for i in range(2)]
    manager = reload(core)
    for folder in folders:
        core.reserve_script(folder.name, ['#LAZY-DELETE-NODEPACK', str(folder)])
    manager.repo_update = lambda path, **kwargs: core.ManagedResult('skip').with_msg('Up to date')
    both_read = threading.Barrier(2, timeout=1)
    is_lazy_delete_of = core.is_lazy_delete_of

    def after_both_read(line, fullpath):
        try:
            both_read.wait()
        except threading.BrokenBarrierError:
            pass
        return is_lazy_delete_of(line, fullpath)
    monkeypatch.setattr(core, 'is_lazy_delete_of', after_both_read)
    namespace = {'unified_manager': manager, 'print': lambda *args, **kwargs: None, 'concurrent': concurrent, 'threading': threading,
                 'traceback': traceback, 'cmd_ctx': types.SimpleNamespace(no_deps=False)}
    cm_cli_function('update_node', namespace)
    update_parallel = cm_cli_function('update_parallel', namespace)

    update_parallel([f'{folder.name}@unknown' for folder in folders])

    assert reserved(scheduled) == []
    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert all(folder.exists() for folder in folders)


@locked_by_permissions
@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_cm_cli_enable_of_what_is_enabled_and_disable_of_what_is_disabled_take_back_its_put_off_deletion(core, custom_nodes, scheduled):  # noqa: F811
    enabled = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    disabled = pack(custom_nodes / '.disabled/comfyui-baz@2_0_0', 'comfyui-baz', version='2.0.0', tracking=True)
    manager = reload(core)
    for name, folder in (('comfyui-foo', enabled), ('comfyui-baz', disabled)):
        locked(folder)
        try:
            assert manager.unified_uninstall(name, False).msg == PUT_OFF + str(folder)
        finally:
            unlock(custom_nodes)
    said = []
    namespace = {'unified_manager': manager, 'print': lambda line: said.append(' '.join(line.split()))}

    cm_cli_function('enable_node', namespace)('comfyui-foo', cnt_msg='1/1')
    cm_cli_function('disable_node', namespace)('comfyui-baz', cnt_msg='1/1')

    assert said == ['1/1 [ SKIP ] comfyui-foo => Already enabled', '1/1 [ SKIP ] comfyui-baz => Already disabled']
    assert reserved(scheduled) == []


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_cm_cli_disable_of_a_disabled_version_leaves_the_enabled_one(core, custom_nodes, scheduled):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)
    pack(custom_nodes / '.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
    said = []
    namespace = {'unified_manager': reload(core), 'print': lambda line: said.append(' '.join(line.split()))}

    cm_cli_function('disable_node', namespace)('comfyui-foo@1.0.0', cnt_msg='1/1')

    assert said == ['1/1 [ SKIP ] comfyui-foo@1.0.0 => Already disabled']
    assert listing(custom_nodes) == ['comfyui-foo', '.disabled/comfyui-foo@1_0_0']


@pytest.mark.parametrize('action', ['install', 'enable', 'update'])
def test_an_action_that_finds_an_unknown_nodepack_and_keeps_it_takes_back_its_put_off_deletion(core, custom_nodes, scheduled, action):  # noqa: F811
    folder = pack(custom_nodes / 'ComfyUI-Bar', git_url='https://github.com/example/ComfyUI-Bar')
    manager = reload(core)
    manager.repo_update = lambda path, **kwargs: core.ManagedResult('skip').with_msg('Up to date')
    core.reserve_script('ComfyUI-Bar', ['#LAZY-DELETE-NODEPACK', str(folder)])

    res = {'install': lambda: asyncio.run(manager.install_by_id('ComfyUI-Bar', 'unknown')),
           'enable': lambda: manager.unified_enable('ComfyUI-Bar'),
           'update': lambda: manager.unified_update('ComfyUI-Bar', 'unknown')}[action]()

    assert (res.result, res.action) == (True, 'skip')
    assert reserved(scheduled) == []


def test_a_cancel_of_a_put_off_deletion_keeps_the_other_lines_and_the_mode_of_the_scripts(core, custom_nodes, scheduled):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(folder)])
    core.reserve_script('comfyui-bar', ['#LAZY-DELETE-NODEPACK', str(custom_nodes / 'comfyui-bar')])
    scheduled.chmod(0o644)

    core.cancel_lazy_delete(str(folder))

    assert [line[2] for line in reserved(scheduled)] == [str(custom_nodes / 'comfyui-bar')]
    if os.name != 'nt':  # Windows keeps no permission bits for the group and others
        assert oct(scheduled.stat().st_mode & 0o777) == oct(0o644)


def held(source, target):
    raise PermissionError(13, 'The process cannot access the file because it is being used by another process', target)


def test_a_cancel_that_cannot_replace_the_scripts_fails_and_keeps_them(core, custom_nodes, scheduled, monkeypatch):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(folder)])
    before = scheduled.read_bytes()
    monkeypatch.setattr(core.os, 'replace', held)

    with pytest.raises(PermissionError):
        core.cancel_lazy_delete(str(folder))

    assert scheduled.read_bytes() == before
    assert sorted(x.name for x in scheduled.parent.iterdir()) == ['install-scripts.txt']


def on_disk(custom_nodes):  # noqa: F811
    return sorted((path.relative_to(custom_nodes).as_posix(), path.stat().st_size if path.is_file() else None) for path in custom_nodes.rglob('*'))


PUTTING = {
    'install of a registry version': (lambda tree, nodes, monkeypatch: registry_api(monkeypatch, tree),
                                      lambda manager: asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1')), 'comfyui-foo'),
    'install of a nightly': (lambda tree, nodes, monkeypatch: (registry_api(monkeypatch, tree), git_clone_stand_in(monkeypatch, tree)),
                             lambda manager: asyncio.run(manager.install_by_id('comfyui-foo', 'nightly')), 'comfyui-foo'),
    'version switch': (lambda tree, nodes, monkeypatch: (pack(nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True),
                                                         registry_with_every_version(monkeypatch, tree)),
                       lambda manager: asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1')), 'comfyui-foo'),
    'install of the installed version': (lambda tree, nodes, monkeypatch: (pack(nodes / 'comfyui-foo', 'comfyui-foo', tracking=True),
                                                                           registry_api(monkeypatch, tree)),
                                         lambda manager: asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1')), 'comfyui-foo'),
    'nightly in place of the registry version': (
        lambda tree, nodes, monkeypatch: (pack(nodes / 'comfyui-foo', 'comfyui-foo', tracking=True),
                                          registry_api(monkeypatch, tree), git_clone_stand_in(monkeypatch, tree)),
        lambda manager: asyncio.run(manager.install_by_id('comfyui-foo', 'nightly')), 'comfyui-foo'),
    'registry version in place of the nightly': (
        lambda tree, nodes, monkeypatch: (pack(nodes / 'comfyui-foo', 'comfyui-foo', git_url=FOO_URL), registry_api(monkeypatch, tree)),
        lambda manager: asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1')), 'comfyui-foo'),
    'enable': (lambda tree, nodes, monkeypatch: pack(nodes / '.disabled/comfyui-foo@1_0_1', 'comfyui-foo', tracking=True),
               lambda manager: manager.unified_enable('comfyui-foo'), 'comfyui-foo'),
    'enable in place of the enabled version': (
        lambda tree, nodes, monkeypatch: (pack(nodes / 'comfyui-foo', 'comfyui-foo', tracking=True),
                                          pack(nodes / '.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)),
        lambda manager: manager.unified_enable('comfyui-foo', '1.0.0'), 'comfyui-foo'),
    'disable': (lambda tree, nodes, monkeypatch: pack(nodes / 'comfyui-foo', 'comfyui-foo', tracking=True),
                lambda manager: manager.unified_disable('comfyui-foo', False), '.disabled/comfyui-foo@1_0_1'),
    'update': (lambda tree, nodes, monkeypatch: (pack(nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True),
                                                 registry_api(monkeypatch, tree)),
               lambda manager: manager.unified_update('comfyui-foo'), 'comfyui-foo'),
    'fix': (lambda tree, nodes, monkeypatch: pack(nodes / 'comfyui-foo', 'comfyui-foo', tracking=True),
            lambda manager: manager.unified_fix('comfyui-foo', '1.0.1'), 'comfyui-foo'),
}


@pytest.mark.parametrize('action', PUTTING)
def test_an_action_that_puts_or_keeps_a_nodepack_where_a_deletion_is_put_off_fails_with_nothing_changed_when_it_cannot_take_the_deletion_back(
        core, custom_nodes, scheduled, monkeypatch, action):  # noqa: F811
    setup, act, path = PUTTING[action]
    setup(core, custom_nodes, monkeypatch)
    manager = reload(core)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(custom_nodes / path)])
    before = [scheduled.read_bytes(), on_disk(custom_nodes)]
    monkeypatch.setattr(core.os, 'replace', held)

    try:
        answer = act(manager).result
    except OSError:
        answer = 'raised'

    assert answer in (False, 'raised')
    assert [scheduled.read_bytes(), on_disk(custom_nodes)] == before


@pytest.mark.parametrize('core', ['glob'], indirect=True)
def test_an_install_by_git_url_fails_with_nothing_cloned_when_it_cannot_take_back_the_deletion_put_off_for_its_folder(
        core, custom_nodes, scheduled, monkeypatch):  # noqa: F811
    git_clone_stand_in(monkeypatch, core)
    reload(core)
    core.reserve_script('ComfyUI-Other', ['#LAZY-DELETE-NODEPACK', str(custom_nodes / 'ComfyUI-Other')])
    before = scheduled.read_bytes()
    monkeypatch.setattr(core.os, 'replace', held)

    assert asyncio.run(core.gitclone_install('https://github.com/someone/ComfyUI-Other')).result is False
    assert (scheduled.read_bytes(), listing(custom_nodes)) == (before, [])


def test_an_uninstall_goes_on_and_warns_when_it_cannot_take_back_the_deletion_put_off_for_its_folder(core, custom_nodes, scheduled,  # noqa: F811
                                                                                                     monkeypatch, caplog):
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(folder)])
    monkeypatch.setattr(core.os, 'replace', held)

    assert manager.unified_uninstall('comfyui-foo', False).result is True
    assert listing(custom_nodes) == []
    assert [record.levelname for record in caplog.records if str(folder) in record.getMessage()] == ['WARNING']


@pytest.mark.parametrize('core, ask', [('glob', 'queue'), ('legacy', 'queue'), ('legacy', 'git url')], indirect=['core'])
def test_an_install_of_the_installed_nodepack_takes_back_its_put_off_deletion(core, custom_nodes, scheduled, reservations, monkeypatch, ask):  # noqa: F811
    if ask == 'git url':
        folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', git_url=FOO_URL)
    else:
        folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    registry_versions(monkeypatch, core)
    reload(core)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(folder)])

    if ask == 'queue':
        assert reserve(core, monkeypatch, 'install')[0] == 'skip'
    else:
        assert post(git_url_route(core), '{"url": "%s"}' % FOO_URL) == (200, {'changed': False})

    assert (reserved(scheduled), reservations.view()) == ([], {})


OTHER_URL = 'https://github.com/someone/ComfyUI-Other'


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('installed, asked, answer, left', [
    (OTHER_URL, OTHER_URL, (200, {'changed': True, 'canceled': 'uninstall'}), (False, [])),
    (OTHER_URL, OTHER_URL + '.git', (200, {'changed': True, 'canceled': 'uninstall'}), (False, [])),
    ('https://github.com/other/ComfyUI-Other', OTHER_URL, (400, "Already exists: '<the folder>'"), (True, ['ComfyUI-Other'])),
], ids=['the address it was cloned from', 'that address with .git', 'another repository in its folder'])
def test_an_install_by_git_url_of_the_repository_of_an_installed_unknown_nodepack_keeps_it(
        core, custom_nodes, scheduled, reservations, monkeypatch, installed, asked, answer, left):  # noqa: F811
    folder = pack(custom_nodes / 'ComfyUI-Other', git_url=installed)
    reload(core)
    reservations.request('ComfyUI-Other', reservations.Plan('uninstall', {'id': 'ComfyUI-Other', 'is_unknown': True}))
    core.reserve_script('ComfyUI-Other', ['#LAZY-DELETE-NODEPACK', str(folder)])

    status, said = post(git_url_route(core), json.dumps({'url': asked}))

    assert (status, said if status == 200 else said.replace(str(folder), '<the folder>')) == answer
    assert (reserved(scheduled) != [], list(reservations.view())) == left
    assert listing(custom_nodes) == ['ComfyUI-Other']


@pytest.mark.parametrize('core', ['glob'], indirect=True)
def test_an_install_by_git_url_from_cm_cli_of_the_repository_of_an_installed_unknown_nodepack_keeps_it(
        core, custom_nodes, scheduled, monkeypatch):  # noqa: F811
    folder = pack(custom_nodes / 'ComfyUI-Other', git_url=OTHER_URL)
    reload(core)
    core.reserve_script('ComfyUI-Other', ['#LAZY-DELETE-NODEPACK', str(folder)])

    result = asyncio.run(core.gitclone_install(OTHER_URL))

    assert (result.result, result.action) == (True, 'skip')
    assert (reserved(scheduled), listing(custom_nodes)) == ([], ['ComfyUI-Other'])


def test_a_queue_task_that_cannot_take_back_the_put_off_deletion_fails_and_changes_nothing(core, custom_nodes, scheduled, reservations,  # noqa: F811
                                                                                          monkeypatch):
    installed = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
    registry_versions(monkeypatch, core)
    reload(core)
    reservations.request('comfyui-foo', reservations.Plan('uninstall', {'id': 'comfyui-foo', 'is_unknown': False}))
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(installed)])
    before = scheduled.read_bytes()
    monkeypatch.setattr(core.os, 'replace', held)

    answer = reserve(core, monkeypatch, 'enable')

    assert answer[0] not in ('success', 'skip')
    assert (scheduled.read_bytes(), reservations.view()) == (before, {'comfyui-foo': {'kind': 'uninstall', 'version': None}})


links_need_a_privilege_on_windows = pytest.mark.skipif(os.name == 'nt', reason='a symbolic link needs a privilege on Windows')


@links_need_a_privilege_on_windows
def test_an_uninstall_of_a_nodepack_whose_folder_is_a_link_removes_the_link_and_leaves_its_target(core, custom_nodes, scheduled, tmp_path):  # noqa: F811
    target = pack(tmp_path / 'elsewhere' / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
    os.symlink(target, custom_nodes / 'comfyui-foo')
    manager = reload(core)

    result = manager.unified_uninstall('comfyui-foo', False)

    assert (result.result, result.msg) == (True, None)
    assert not os.path.lexists(custom_nodes / 'comfyui-foo')
    assert sorted(path.name for path in target.iterdir()) == ['.tracking', '__init__.py', 'pyproject.toml']
    assert (listing(custom_nodes), reserved(scheduled)) == ([], [])


@links_need_a_privilege_on_windows
@pytest.mark.parametrize('dangling', [False, True], ids=['to a folder', 'to nothing'])
def test_the_start_deletes_a_link_whose_deletion_was_put_off_and_leaves_its_target(core, custom_nodes, scheduled, monkeypatch, tmp_path, dangling):  # noqa: F811
    target = pack(tmp_path / 'elsewhere' / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
    os.symlink(tmp_path / 'gone' if dangling else target, custom_nodes / 'comfyui-foo')
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(custom_nodes / 'comfyui-foo')])

    a_start(monkeypatch, scheduled, custom_nodes)

    assert not os.path.lexists(custom_nodes / 'comfyui-foo')
    assert sorted(path.name for path in target.iterdir()) == ['.tracking', '__init__.py', 'pyproject.toml']
    assert not scheduled.exists()


@pytest.mark.parametrize('installed', ['1.0.0', '1.0.1'], ids=['an update is available', 'up to date'])
def test_update_all_leaves_out_a_nodepack_whose_deletion_is_put_off(core, custom_nodes, scheduled, reservations, monkeypatch, installed):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version=installed, tracking=True)
    pack(custom_nodes / 'comfyui-bar', 'comfyui-bar', version='1.0.0', tracking=True)
    registry_versions(monkeypatch, core)
    reload(core)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(folder)])

    assert update_all(monkeypatch, core) == ['comfyui-bar']
    assert reserved(scheduled) == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(folder)]]


def test_an_update_of_update_all_that_finds_the_nodepack_up_to_date_takes_back_no_put_off_deletion(core, custom_nodes, scheduled, reservations,  # noqa: F811
                                                                                                    monkeypatch):
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)
    registry_versions(monkeypatch, core)
    reload(core)
    queued = update_all_queue(monkeypatch, core)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(folder)])  # put off after Update All took its list

    if core.__name__.endswith('glob.manager_core'):
        answers = [result for _, result, _ in run_glob_worker(monkeypatch, core, *queued)]
    else:
        answers = [result['msg'] for result, _ in ended(core, monkeypatch, *queued).values()]

    assert answers == ['skip']
    assert (reserved(scheduled), reservations.view()) == ([['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(folder)]], {})


@pytest.mark.parametrize('fails', [1, 2], ids=['the first write of its line fails', 'no write of its line works'])
def test_an_uninstall_that_moved_the_folder_to_the_trash_has_removed_it_also_when_the_line_of_the_trash_cannot_be_written(
        core, custom_nodes, scheduled, monkeypatch, caplog, fails):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
    manager = reload(core)
    monkeypatch.setattr(core.manager_util, 'force_rmtree', lambda path, *args, **kwargs: (_ for _ in ()).throw(PermissionError(13, 'in use', path)))
    monkeypatch.setattr(core.shutil, 'rmtree', lambda path, ignore_errors=False, **kwargs: None)
    reserve_script, written = core.reserve_script, []

    def reserve_script_that_fails(title, cmds):
        written.append(cmds[1])
        if len(written) <= fails:
            raise PermissionError(13, 'install-scripts.txt is held by another process')
        return reserve_script(title, cmds)
    monkeypatch.setattr(core, 'reserve_script', reserve_script_that_fails)

    result = manager.unified_uninstall('comfyui-foo', False)

    trash, = (custom_nodes / '.disabled' / '.trash').iterdir()
    assert (result.result, result.msg) == (True, None)
    assert (folder.exists(), 'comfyui-foo' in manager.active_nodes) == (False, False)
    assert written == [str(trash)]
    assert reserved(scheduled) == []
    assert [record.levelname for record in caplog.records if str(trash) in record.getMessage()] == ['WARNING']


@pytest.mark.parametrize('kind, folder, version', [('enable', 'comfyui-foo', '1.0.0'), ('disable', '.disabled/comfyui-foo@1_0_0', '1.0.0'),
                                                   ('update', 'comfyui-foo', '1.0.1')],
                         ids=['an enable of the enabled nodepack', 'a disable of the disabled nodepack', 'an update of the nodepack that is up to date'])
def test_a_queue_task_that_finds_the_nodepack_as_it_asks_takes_back_its_put_off_deletion(core, custom_nodes, scheduled, reservations,  # noqa: F811
                                                                                        monkeypatch, kind, folder, version):
    installed = pack(custom_nodes / folder, 'comfyui-foo', version=version, tracking=True)
    registry_versions(monkeypatch, core)
    reload(core)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(installed)])

    answer = reserve(core, monkeypatch, kind)

    assert answer[0] == 'skip'
    assert (reserved(scheduled), reservations.view(), listing(custom_nodes)) == ([], {}, [folder])


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('folder, said', [
    ('comfyui-manager', '1/1 [ SKIP ] comfyui-manager => Already enabled'),
    ('.disabled/comfyui-manager@4_5_0', "1/1 [ FAIL ] comfyui-manager => ignored: enabling 'comfyui-manager'"),
], ids=['enabled', 'disabled'])
def test_cm_cli_enable_of_the_manager_answers_as_the_release_did(core, custom_nodes, scheduled, monkeypatch, folder, said):  # noqa: F811
    import test_invalid_installation
    monkeypatch.setattr(test_invalid_installation, 'REGISTRY', test_invalid_installation.REGISTRY + [
        {'id': 'comfyui-manager', 'name': 'ComfyUI-Manager', 'repository': 'https://github.com/Comfy-Org/ComfyUI-Manager',
         'publisher': {'name': 'example'}, 'description': '', 'latest_version': {'version': '4.6.0'}}])
    pack(custom_nodes / folder, 'comfyui-manager', version='4.5.0', tracking=True)
    printed = []
    namespace = {'unified_manager': reload(core), 'print': lambda line: printed.append(' '.join(line.split()))}

    cm_cli_function('enable_node', namespace)('comfyui-manager', cnt_msg='1/1')

    assert printed == [said]


def a_put_off_deletion_of_the_registry_folder(core, custom_nodes, monkeypatch):  # noqa: F811
    registry = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    pack(custom_nodes / 'foo-fork', git_url='https://github.com/someone/comfyui-foo')
    registry_api(monkeypatch, core)
    manager = reload(core)
    manager.repo_update = lambda path, **kwargs: core.ManagedResult('skip').with_msg('Up to date')
    locked(registry)
    try:
        assert manager.unified_uninstall('comfyui-foo', False).msg == PUT_OFF + str(registry)
    finally:
        unlock(custom_nodes)
    return reload(core), registry


@locked_by_permissions
@pytest.mark.parametrize('action', ['install', 'enable', 'update', 'cm-cli install'])
def test_an_action_on_a_fork_whose_key_is_a_registry_id_leaves_the_put_off_deletion_of_the_registry_folder(
        core, custom_nodes, scheduled, monkeypatch, action):  # noqa: F811
    manager, registry = a_put_off_deletion_of_the_registry_folder(core, custom_nodes, monkeypatch)
    manager.repo_update = lambda path, **kwargs: core.ManagedResult('skip').with_msg('Up to date')
    said = []

    res = {'install': lambda: asyncio.run(manager.install_by_id('comfyui-foo', 'unknown')),
           'enable': lambda: manager.unified_enable('comfyui-foo', 'unknown'),
           'update': lambda: manager.unified_update('comfyui-foo', 'unknown'),
           'cm-cli install': lambda: cm_cli_function('install_node', {
               'asyncio': asyncio, 'unified_manager': manager, 'core': core, 'glob_core': import_reader('glob'), 'print': lambda *args, **kwargs: said.append(' '.join(str(args[0]).split())),
               'cmd_ctx': types.SimpleNamespace(channel='default', mode='cache', no_deps=False)})('comfyui-foo@unknown', cnt_msg='1/1')}[action]()

    if action == 'cm-cli install':
        assert said == ['1/1 [ SKIP ] comfyui-foo => Already installed']
    else:
        assert (res.result, res.action) == (True, 'skip')
    assert reserved(scheduled) == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(registry)]]


@locked_by_permissions
def test_an_update_that_is_not_available_leaves_the_put_off_deletion_of_the_enabled_folder(core, custom_nodes, scheduled, monkeypatch):  # noqa: F811
    manager, registry = a_put_off_deletion_of_the_registry_folder(core, custom_nodes, monkeypatch)

    res = manager.unified_update('comfyui-foo', 'nightly')

    assert (res.result, res.msg) == (False, 'Update not available: comfyui-foo@nightly')
    assert reserved(scheduled) == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(registry)]]


@locked_by_permissions
@pytest.mark.parametrize('version', ['latest', '1.0.1'])
def test_a_snapshot_restore_that_finds_the_version_in_place_takes_back_its_put_off_deletion(core, custom_nodes, scheduled, monkeypatch, tmp_path,  # noqa: F811
                                                                                           version):
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    registry_api(monkeypatch, core)
    monkeypatch.setattr(core.manager_util, 'restore_pip_snapshot', lambda *args, **kwargs: [], raising=False)
    manager = reload(core)
    locked(folder)
    try:
        assert manager.unified_uninstall('comfyui-foo', False).msg == PUT_OFF + str(folder)
    finally:
        unlock(custom_nodes)
    reload(core)
    snapshot = tmp_path / 'snapshot.json'
    snapshot.write_text(f'{{"cnr_custom_nodes": {{"comfyui-foo": "{version}"}}, "git_custom_nodes": {{}}, "file_custom_nodes": []}}')

    asyncio.run(core.restore_snapshot(str(snapshot)))

    assert reserved(scheduled) == []
    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert folder.exists()


def test_an_install_script_reserved_while_a_put_off_deletion_is_cancelled_is_kept(core, custom_nodes, scheduled, monkeypatch):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(folder)])
    read, appended = threading.Event(), threading.Event()
    is_lazy_delete_of = core.is_lazy_delete_of

    def after_the_append(line, fullpath):
        read.set()
        appended.wait(timeout=1)
        return is_lazy_delete_of(line, fullpath)
    monkeypatch.setattr(core, 'is_lazy_delete_of', after_the_append)
    cancel = threading.Thread(target=core.cancel_lazy_delete, args=(str(folder),))
    cancel.start()

    def reserve():
        read.wait(timeout=1)
        core.reserve_script(str(custom_nodes / 'comfyui-bar'), ['#LAZY-INSTALL-SCRIPT', sys.executable])
        appended.set()
    append = threading.Thread(target=reserve)
    append.start()
    cancel.join()
    append.join()

    assert reserved(scheduled) == [[str(custom_nodes / 'comfyui-bar'), '#LAZY-INSTALL-SCRIPT', sys.executable]]


@locked_by_permissions
@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_cm_cli_disable_of_a_named_disabled_version_takes_back_its_put_off_deletion(core, custom_nodes, scheduled):  # noqa: F811
    enabled = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.1', tracking=True)
    disabled = pack(custom_nodes / '.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)
    manager = reload(core)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(disabled)])
    said = []
    namespace = {'unified_manager': manager, 'print': lambda line: said.append(' '.join(line.split()))}

    cm_cli_function('disable_node', namespace)('comfyui-foo@1.0.0', cnt_msg='1/1')

    assert said == ['1/1 [ SKIP ] comfyui-foo@1.0.0 => Already disabled']
    assert reserved(scheduled) == []
    assert listing(custom_nodes) == ['comfyui-foo', '.disabled/comfyui-foo@1_0_0']
    assert enabled.exists()


def a_start(monkeypatch, scheduled, custom_nodes):  # noqa: F811
    startup = startup_functions(lambda name, module: monkeypatch.setitem(sys.modules, name, module),
                                script_list_path=str(scheduled), shutil=shutil, platform=platform, subprocess=subprocess, script_executed=False,
                                folder_paths=types.SimpleNamespace(get_folder_paths=lambda name: [str(custom_nodes)]))
    startup['execute_startup_script']()
    return startup['script_executed']


@locked_by_permissions
def test_a_start_whose_list_of_put_off_deletions_cannot_be_rewritten_goes_on_and_keeps_the_list(core, custom_nodes, scheduled, monkeypatch, caplog):  # noqa: F811
    held = pack(custom_nodes / 'ComfyUI-Bar', git_url='https://github.com/example/ComfyUI-Bar')
    deletable = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    for name, folder in (('ComfyUI-Bar', held), ('comfyui-foo', deletable)):
        core.reserve_script(name, ['#LAZY-DELETE-NODEPACK', str(folder)])
    before = scheduled.read_bytes()
    rmtree = core.manager_util.force_rmtree
    monkeypatch.setattr(core.manager_util, 'force_rmtree', lambda path: rmtree(path) if path != str(held) else (_ for _ in ()).throw(
        PermissionError(13, 'The process cannot access the file because it is being used by another process', path)))
    scheduled.parent.chmod(0o555)
    try:
        restarts = [a_start(monkeypatch, scheduled, custom_nodes) for _ in range(2)]
    finally:
        scheduled.parent.chmod(0o755)

    # a restart would carry out the same list again, start after start
    assert (restarts, deletable.exists(), held.exists()) == ([False, False], False, True)
    assert scheduled.read_bytes() == before
    assert [record.levelname for record in caplog.records if str(scheduled) in record.getMessage()] == ['ERROR', 'ERROR']


@locked_by_permissions
def test_a_put_off_deletion_that_fails_again_at_the_start_stays_put_off_for_the_next_start(core, custom_nodes, scheduled, monkeypatch):  # noqa: F811
    held = pack(custom_nodes / 'ComfyUI-Bar', git_url='https://github.com/example/ComfyUI-Bar')
    deletable = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    gone = custom_nodes / 'comfyui-gone'
    gone.mkdir()
    for name, folder in (('ComfyUI-Bar', held), ('comfyui-foo', deletable), ('comfyui-bar', held), ('ComfyUI-Bar', held), ('comfyui-gone', gone)):
        core.reserve_script(name, ['#LAZY-DELETE-NODEPACK', str(folder)])
    gone.rmdir()
    locked(held)
    try:
        restarts = a_start(monkeypatch, scheduled, custom_nodes)
        assert reserved(scheduled) == [['ComfyUI-Bar', '#LAZY-DELETE-NODEPACK', str(held)]]
        assert not deletable.exists()
        assert restarts is True

        assert a_start(monkeypatch, scheduled, custom_nodes) is False
        assert reserved(scheduled) == [['ComfyUI-Bar', '#LAZY-DELETE-NODEPACK', str(held)]]
    finally:
        unlock(custom_nodes)

    assert a_start(monkeypatch, scheduled, custom_nodes) is True
    assert not held.exists()
    assert not scheduled.exists()
