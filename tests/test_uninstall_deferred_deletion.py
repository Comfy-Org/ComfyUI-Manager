import ast
import asyncio
import concurrent.futures
import io
import logging
import os
import platform
import shutil
import subprocess
import sys
import threading
import traceback
import types

import pytest
import rich.console

from test_invalid_installation import (apply_reserved, cm_cli_function, core, custom_nodes, listing, pack,  # noqa: F401 -- fixtures
                                       git_clone_stand_in, registry_api, registry_with_every_version, reload, reservations)
from test_version_switch_old_files import startup_functions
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


def restart(monkeypatch, scheduled, custom_nodes):  # noqa: F811
    startup = startup_functions(lambda name, module: monkeypatch.setitem(sys.modules, name, module),
                                script_list_path=str(scheduled), shutil=shutil, platform=platform, subprocess=subprocess,
                                folder_paths=types.SimpleNamespace(get_folder_paths=lambda name: [str(custom_nodes)]))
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
def test_a_reserved_uninstall_that_the_start_puts_off_is_an_error_and_the_same_start_deletes_it_next(core, custom_nodes, reservations,  # noqa: F811
                                                                                                   monkeypatch, scheduled):
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    reservations.request('comfyui-foo', reservations.Plan('uninstall', {'id': 'comfyui-foo', 'is_unknown': False}))
    locked(folder)
    try:
        code, said, results = apply_reserved(core)
    finally:
        unlock(custom_nodes)

    assert code == 1
    assert results == {'comfyui-foo': {'kind': 'uninstall', 'status': 'error', 'msg': PUT_OFF + str(folder)}}
    assert reserved(scheduled) == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(folder)]]

    assert restart(monkeypatch, scheduled, custom_nodes) == []
    assert not folder.exists()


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


@locked_by_permissions
def test_an_uninstall_that_cancels_no_deletion_does_not_write_the_scripts(core, custom_nodes, scheduled):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)
    scripts_around(scheduled, custom_nodes, ['comfyui-baz', '#LAZY-DELETE-NODEPACK', str(custom_nodes / 'comfyui-baz')])
    before = scheduled.read_bytes()
    scheduled.chmod(0o444)

    assert manager.unified_uninstall('comfyui-foo', False).result is True
    assert not folder.exists()
    assert scheduled.read_bytes() == before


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
        # an uninstall of an unknown nodepack raises instead of putting the deletion off: the line is one an earlier version left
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
def test_an_action_goes_on_when_the_put_off_deletions_cannot_be_read(core, custom_nodes, scheduled, caplog):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    manager = reload(core)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(custom_nodes / '.disabled/comfyui-foo@1_0_1')])
    scheduled.chmod(0)
    try:
        res = manager.unified_disable('comfyui-foo', False)
    finally:
        scheduled.chmod(0o644)

    assert res.result is True
    assert listing(custom_nodes) == ['.disabled/comfyui-foo@1_0_1']
    assert [record.levelname for record in caplog.records if 'install-scripts.txt' in record.getMessage()] == ['ERROR']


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
    # both updates read the put-off deletions before either writes them back, unless one waits for the other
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
    # an uninstall of an unknown nodepack raises instead of putting the deletion off: the line is one an earlier version left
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


def test_a_cancel_that_cannot_replace_the_scripts_says_so_in_one_line_and_keeps_them(core, custom_nodes, scheduled, monkeypatch, caplog):  # noqa: F811
    folder = pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(folder)])
    before = scheduled.read_bytes()

    def held(source, target):
        raise PermissionError(13, 'The process cannot access the file because it is being used by another process', target)
    monkeypatch.setattr(core.os, 'replace', held)

    core.cancel_lazy_delete(str(folder))

    assert [record.levelname for record in caplog.records if 'install-scripts.txt' in record.getMessage()] == ['ERROR']
    assert scheduled.read_bytes() == before
    assert sorted(x.name for x in scheduled.parent.iterdir()) == ['install-scripts.txt']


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
def test_an_action_on_a_fork_whose_key_is_a_registry_id_leaves_the_put_off_deletion_of_the_registry_folder(  # noqa: F811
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
    # the cancel has read the file; the other thread appends before the cancel writes it back, unless the cancel holds the file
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

        # a start that finds only the deletion that fails again does not restart for it
        assert a_start(monkeypatch, scheduled, custom_nodes) is False
        assert reserved(scheduled) == [['ComfyUI-Bar', '#LAZY-DELETE-NODEPACK', str(held)]]
    finally:
        unlock(custom_nodes)

    assert a_start(monkeypatch, scheduled, custom_nodes) is True
    assert not held.exists()
    assert not scheduled.exists()
