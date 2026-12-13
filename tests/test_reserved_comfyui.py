import ast
import asyncio
import configparser
import importlib
import io
import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web

from legacy_html_testutil import PACKAGE, load_functions
from test_check_update_server import ended, listed  # noqa: F401 -- fixture
from test_invalid_installation import (apply_reserved, cm_cli_function, core, custom_nodes, listing, pack, reload, reservations,  # noqa: F401 -- fixtures
                                       run_glob_worker)
from test_pip_blacklist_matching import set_lists  # noqa: F401 -- fixture
from test_reserved_actions import cancel_of, glob_routes, glob_task, import_glob_security_utils, legacy_rows, post, reserved_file, routes_of

KEY = '/comfyui'
UPDATE = {KEY: {'kind': 'update-comfyui', 'version': None}}


def git(path, *args):
    return subprocess.run(['git', '-C', str(path), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'commit.gpgsign=false',
                           '-c', 'tag.gpgsign=false', *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(path, requirement, tag=None):
    (path / 'requirements.txt').write_text(f'{requirement}\n')
    git(path, 'add', '.')
    git(path, 'commit', '-q', '-m', requirement)
    if tag:
        git(path, 'tag', tag)


@pytest.fixture
def comfyui(core, custom_nodes, set_lists, monkeypatch, tmp_path):  # noqa: F811
    if shutil.which('git') is None:
        pytest.skip('git is not installed')
    # git takes its repository from these when they are set, as they are under a git hook
    for name in [name for name in os.environ if name.startswith('GIT_')]:
        monkeypatch.delenv(name)
    (tmp_path / 'gitconfig').write_text('')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(tmp_path / 'gitconfig'))
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')

    remote = tmp_path / 'remote'
    remote.mkdir()
    git(remote, 'init', '-q', '-b', 'master')
    (remote / 'folder_paths.py').write_text('')
    commit(remote, 'zz-comfyui==1.0', 'v0.3.59')
    commit(remote, 'zz-comfyui==2.0', 'v0.3.60')
    path = tmp_path / 'ComfyUI'
    subprocess.run(['git', 'clone', '-q', str(remote), str(path)], check=True, capture_output=True)
    git(path, 'reset', '-q', '--hard', 'v0.3.59')
    commit(remote, 'zz-comfyui==3.0', 'v0.3.61')
    commit(remote, 'zz-comfyui==4.0')

    monkeypatch.setattr(core.context, 'comfy_path', str(path))
    monkeypatch.setenv('COMFYUI_PATH', str(path))
    core.get_config()['update_policy'] = 'stable-comfyui'
    ran, installed = [], {}

    def run_script(cmd, cwd='.'):
        ran.append(cmd[-1])
        name, _, version = cmd[-1].partition('==')
        installed[core.manager_util.normalize_pip_name(name)] = version
        return 0
    monkeypatch.setattr(core.manager_funcs, 'run_script', run_script)
    monkeypatch.setattr(core.manager_util, 'get_installed_packages', lambda renew=False: dict(installed))
    manager_requirements = []
    if core.__name__.endswith('legacy.manager_core'):
        monkeypatch.setattr(core, 'install_manager_requirements', manager_requirements.append)
    written = []
    monkeypatch.setattr(core, 'write_config', lambda: written.append(core.get_config().get('update_policy')))
    return SimpleNamespace(path=path, remote=remote, ran=ran, installed=installed, manager_requirements=manager_requirements, written=written)


def state(comfyui):
    return git(comfyui.path, 'rev-parse', 'HEAD'), git(comfyui.path, 'rev-parse', '--abbrev-ref', 'HEAD'), git(comfyui.path, 'status', '--porcelain')


def at(comfyui, ref):
    return git(comfyui.path, 'rev-parse', 'HEAD') == git(comfyui.remote, 'rev-parse', f'{ref}^{{commit}}')


def unreachable(comfyui):
    git(comfyui.path, 'remote', 'set-url', 'origin', str(comfyui.path.parent / 'nowhere'))


def scripts(comfyui):
    path = Path(comfyui.path.parent / 'startup-scripts' / 'install-scripts.txt')
    return [ast.literal_eval(line) for line in path.read_text().splitlines()] if path.exists() else []


def ask_update(core, monkeypatch, stable):  # noqa: F811
    if core.__name__.endswith('glob.manager_core'):
        (_, answer, status), = run_glob_worker(monkeypatch, core, glob_task(monkeypatch, 'update-comfyui', {'is_stable': stable}))
        return answer, status
    return tuple(ended(core, monkeypatch, ('update-comfyui', ('comfyui', stable)))['comfyui'])


def switch_route(core, allowed):  # noqa: F811
    return load_functions(PACKAGE / 'legacy/manager_server.py', {'comfyui_switch_version'}, {
        'routes': web.RouteTableDef(), 'web': web, 'json': json, 'logging': logging, 'core': core,
        'reserved_actions': importlib.import_module('comfyui_manager.common.reserved_actions'),
        'manager_security': importlib.import_module('comfyui_manager.common.manager_security'),
        'is_allowed_security_level': lambda level: allowed, 'SECURITY_MESSAGE_HIGH_P': ''})['comfyui_switch_version']


def ask_switch(core, monkeypatch, version, allowed=True):  # noqa: F811
    if core.__name__.endswith('glob.manager_core'):
        (_, answer, status), = run_glob_worker(monkeypatch, core, glob_task(monkeypatch, 'update-comfyui', {'target_version': version}),
                                               allowed_levels=('middle', 'middle+', 'high+') if allowed else ('middle', 'middle+'))
        return answer, status
    return post(switch_route(core, allowed), json.dumps({'ver': version}))[0]


SUCCESS = {'glob': ('success', 'success'), 'legacy': 200}


def succeeded(core):  # noqa: F811
    return SUCCESS[core.__name__.split('.')[-2]]


@pytest.mark.parametrize('stable', [True, False], ids=['stable', 'nightly'])
def test_an_update_of_comfyui_is_reserved_without_a_fetch_and_changes_nothing(core, custom_nodes, reservations, comfyui, monkeypatch, stable):  # noqa: F811
    before = state(comfyui)
    unreachable(comfyui)

    answer = ask_update(core, monkeypatch, stable)

    assert answer == (('success', 'success') if core.__name__.endswith('glob.manager_core') else ('success', True))
    assert reservations.view() == UPDATE
    assert reserved_file(reservations)['actions'] == [{'key': KEY, 'kind': 'update-comfyui', 'params': {'stable': stable}}]
    assert state(comfyui) == before
    assert scripts(comfyui) == []
    assert comfyui.ran == comfyui.written == []


@pytest.mark.parametrize('stable, spoil, msg', [
    (True, lambda path: (path / '.git').rename(path / 'not-a-repository'), 'ComfyUI is not a git repository: {path}'),
    (False, lambda path: git(path, 'remote', 'remove', 'origin'), 'ComfyUI has no remote to update from'),
    (True, lambda path: git(path, 'remote', 'remove', 'origin'), 'ComfyUI has no remote to update from'),
], ids=['no repository', 'nightly without a remote', 'a release without a remote'])
def test_an_update_of_comfyui_that_cannot_be_carried_out_is_refused_and_reserves_nothing(core, custom_nodes, reservations, comfyui, monkeypatch,  # noqa: F811
                                                                                         stable, spoil, msg):
    spoil(comfyui.path)

    answer = ask_update(core, monkeypatch, stable)

    msg = msg.format(path=comfyui.path)
    assert answer == ((msg, 'error') if core.__name__.endswith('glob.manager_core') else (msg, False))
    assert reservations.view() == {}


def test_a_switch_of_comfyui_is_reserved_and_leaves_its_head_and_configuration(core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    before = state(comfyui)

    assert ask_switch(core, monkeypatch, 'v0.3.60') == succeeded(core)

    assert reservations.view() == {KEY: {'kind': 'switch-comfyui', 'version': 'v0.3.60'}}
    assert state(comfyui) == before
    assert core.get_config()['update_policy'] == 'stable-comfyui'
    assert comfyui.written == []


@pytest.mark.parametrize('version', ['v9.9.9', 'master'], ids=['a tag it does not have', 'a branch'])
def test_a_switch_of_comfyui_to_a_version_it_does_not_have_is_refused(core, custom_nodes, reservations, comfyui, monkeypatch, version):  # noqa: F811
    before = state(comfyui)

    answer = ask_switch(core, monkeypatch, version)

    assert answer == ((f'Unknown ComfyUI version: {version}', 'error') if core.__name__.endswith('glob.manager_core') else 400)
    assert reservations.view() == {}
    assert state(comfyui) == before


def test_a_switch_to_the_version_comfyui_is_at_takes_back_what_was_reserved_for_it(core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    assert ask_switch(core, monkeypatch, 'v0.3.59') == (('skip', 'skip') if core.__name__.endswith('glob.manager_core') else 200)
    ask_update(core, monkeypatch, True)
    assert reservations.view() == UPDATE

    assert ask_switch(core, monkeypatch, 'v0.3.59') == (('skip', 'skip') if core.__name__.endswith('glob.manager_core') else 200)

    assert reservations.view() == {}


@pytest.mark.parametrize('policy, reserved', [
    ('stable-comfyui', {}),
    ('nightly-comfyui', {KEY: {'kind': 'switch-comfyui', 'version': 'v0.3.59'}}),
], ids=['under the policy of a release', 'under the nightly policy'])
def test_a_switch_to_the_release_comfyui_is_at_is_reserved_while_the_update_policy_is_not_the_one_of_a_release(
        core, custom_nodes, reservations, comfyui, monkeypatch, policy, reserved):  # noqa: F811
    core.get_config()['update_policy'] = policy

    ask_switch(core, monkeypatch, 'v0.3.59')

    assert reservations.view() == reserved


def test_a_switch_of_comfyui_needs_the_level_of_a_switch(core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    git(comfyui.path, 'checkout', '-q', 'v0.3.60')

    answer = ask_switch(core, monkeypatch, 'v0.3.59', allowed=False)

    assert answer == (('failed', 'error') if core.__name__.endswith('glob.manager_core') else 403)
    assert reservations.view() == {}


def test_a_later_update_or_switch_of_comfyui_replaces_the_reserved_one_and_cancel_removes_it(core, custom_nodes, reservations, comfyui,  # noqa: F811
                                                                                             monkeypatch):
    ask_switch(core, monkeypatch, 'v0.3.60')
    ask_update(core, monkeypatch, False)
    assert reserved_file(reservations)['actions'] == [{'key': KEY, 'kind': 'update-comfyui', 'params': {'stable': False}}]

    ask_switch(core, monkeypatch, 'v0.3.60')
    assert reservations.view() == {KEY: {'kind': 'switch-comfyui', 'version': 'v0.3.60'}}

    cancel = routes_of(core, monkeypatch)['cancel_reserved']
    assert post(cancel, json.dumps({'id': KEY})) == (200, {'reserved': {}})
    assert post(cancel, json.dumps({'id': KEY}))[0] == 404


@pytest.mark.parametrize('folder', ['comfyui', 'ComfyUI'])
def test_comfyui_and_a_nodepack_named_like_it_have_reservations_of_their_own(core, custom_nodes, reservations, comfyui, monkeypatch, folder):  # noqa: F811
    pack(custom_nodes / folder, git_url=f'https://github.com/example/{folder}')
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    reload(core)
    ask_update(core, monkeypatch, True)
    for kind, glob_params, legacy_item in (('disable', {'node_name': folder, 'is_unknown': True}, (folder, True)),
                                           ('uninstall', {'node_name': 'comfyui-foo', 'is_unknown': False}, ('comfyui-foo', False))):
        if core.__name__.endswith('glob.manager_core'):
            run_glob_worker(monkeypatch, core, glob_task(monkeypatch, kind, glob_params))
        else:
            ended(core, monkeypatch, (kind, ('row', *legacy_item)))
    assert list(reservations.view()) == [KEY, folder, 'comfyui-foo']

    cancel = routes_of(core, monkeypatch)['cancel_reserved']
    assert post(cancel, json.dumps({'id': folder}))[0] == 200
    assert list(reservations.view()) == [KEY, 'comfyui-foo']
    assert post(cancel, json.dumps({'id': KEY}))[0] == 200
    assert list(reservations.view()) == ['comfyui-foo']


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_no_row_of_the_legacy_list_takes_the_reservation_of_comfyui(core, custom_nodes, reservations, comfyui, monkeypatch, listed):  # noqa: F811
    pack(custom_nodes / 'ComfyUI', git_url='https://github.com/example/ComfyUI')
    reload(core)
    ask_update(core, monkeypatch, True)

    assert [row for row in legacy_rows(core, reservations).values() if 'reserved' in row] == []


def comfyui_first(reservations, custom_nodes, action):  # noqa: F811
    pack(custom_nodes / 'comfyui-foo', 'comfyui-foo', tracking=True)
    reservations.request(KEY, reservations.Plan(*action))
    reservations.request('comfyui-foo', reservations.Plan('disable', {'id': 'comfyui-foo', 'is_unknown': False}))


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_the_start_updates_comfyui_to_its_newest_release_after_the_nodepacks(core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    comfyui_first(reservations, custom_nodes, ('update-comfyui', {'stable': True}))

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, said) == (0, ['1/2 [ DISABLED ] comfyui-foo', '2/2 [ UPDATED ] /comfyui'])
    assert results[KEY] == {'kind': 'update-comfyui', 'status': 'success', 'msg': 'v0.3.61'}
    assert at(comfyui, 'v0.3.61')
    assert comfyui.ran == ['zz-comfyui==3.0']
    assert comfyui.manager_requirements == [str(comfyui.path)]
    assert scripts(comfyui) == []
    assert listing(custom_nodes) == ['.disabled/comfyui-foo@1_0_1']


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_the_start_updates_comfyui_to_the_head_of_its_remote_and_then_finds_it_up_to_date(core, custom_nodes, reservations, comfyui,  # noqa: F811
                                                                                          monkeypatch):
    reservations.request(KEY, reservations.Plan('update-comfyui', {'stable': False}))

    assert apply_reserved(core, monkeypatch)[2] == {KEY: {'kind': 'update-comfyui', 'status': 'success', 'msg': 'nightly'}}
    assert at(comfyui, 'master')
    assert comfyui.ran == ['zz-comfyui==4.0']

    reservations.request(KEY, reservations.Plan('update-comfyui', {'stable': False}))
    assert apply_reserved(core, monkeypatch) == (0, ['1/1 [ SKIPPED ] /comfyui => ComfyUI is already up to date.'], {
        KEY: {'kind': 'update-comfyui', 'status': 'skip', 'msg': 'ComfyUI is already up to date.'}})
    assert comfyui.manager_requirements == [str(comfyui.path)]


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_an_update_of_comfyui_whose_remote_cannot_be_reached_fails_alone(core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    comfyui_first(reservations, custom_nodes, ('update-comfyui', {'stable': False}))
    before = state(comfyui)
    unreachable(comfyui)

    code, said, results = apply_reserved(core, monkeypatch)

    reason = f"fatal: '{comfyui.path.parent / 'nowhere'}' does not appear to be a git repository"
    assert code == 1
    assert said == ['1/2 [ DISABLED ] comfyui-foo', f'2/2 [ FAILED ] /comfyui => update-comfyui: {reason}']
    assert [(result['status'], result['msg']) for result in results.values()] == [('success', ''), ('error', reason)]
    assert state(comfyui) == before
    assert comfyui.ran == comfyui.manager_requirements == []


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('version, ref, requirement, policy', [('v0.3.60', 'v0.3.60', 'zz-comfyui==2.0', 'stable-comfyui'),
                                                              ('nightly', 'master', 'zz-comfyui==4.0', 'nightly-comfyui'),
                                                              ('v0.3.59', 'v0.3.59', 'zz-comfyui==1.0', 'stable-comfyui')],
                         ids=['a release', 'nightly', 'the release it is at under the nightly policy'])
def test_the_start_switches_comfyui_installs_its_requirements_and_then_keeps_the_update_policy_of_the_version(
        core, custom_nodes, reservations, comfyui, monkeypatch, version, ref, requirement, policy):  # noqa: F811
    core.get_config()['update_policy'] = 'nightly-comfyui'
    reservations.request(KEY, reservations.Plan('switch-comfyui', {'version': version}))

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, said) == (0, ['1/1 [ SWITCHED ] /comfyui'])
    assert results == {KEY: {'kind': 'switch-comfyui', 'status': 'success', 'msg': version}}
    assert at(comfyui, ref)
    assert comfyui.ran == [requirement]
    assert comfyui.written == [policy]
    assert comfyui.manager_requirements == []


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('installed, ran', [('2.0', ['zz-comfyui==1.0']), ('1.0', [])], ids=['a newer version', 'the version it pins'])
def test_a_switch_of_comfyui_installs_only_the_requirements_that_the_installed_packages_do_not_meet(
        core, custom_nodes, reservations, comfyui, monkeypatch, installed, ran):  # noqa: F811
    git(comfyui.path, 'checkout', '-q', 'v0.3.60')
    comfyui.installed['zz_comfyui'] = installed
    reservations.request(KEY, core.check_switch_comfyui('v0.3.59'))

    assert apply_reserved(core, monkeypatch)[2] == {KEY: {'kind': 'switch-comfyui', 'status': 'success', 'msg': 'v0.3.59'}}
    assert at(comfyui, 'v0.3.59')
    assert comfyui.ran == ran


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('resolver_runs_next', [True, False], ids=['the resolver runs next', 'no resolver'])
@pytest.mark.parametrize('action, ref, requirement, manager_requirements', [
    (('update-comfyui', {'stable': True}), 'v0.3.61', 'zz-comfyui==3.0', 1),
    (('switch-comfyui', {'version': 'v0.3.60'}), 'v0.3.60', 'zz-comfyui==2.0', 0),
], ids=['an update', 'a switch'])
def test_the_start_installs_the_requirements_of_comfyui_when_it_carries_out_its_update_or_switch(
        core, custom_nodes, reservations, comfyui, monkeypatch, resolver_runs_next, action, ref, requirement, manager_requirements):  # noqa: F811
    reservations.request(KEY, reservations.Plan(*action))

    assert apply_reserved(core, monkeypatch, resolver_runs_next=resolver_runs_next)[0] == 0

    assert at(comfyui, ref)
    assert comfyui.ran == [requirement]
    assert scripts(comfyui) == []
    assert comfyui.manager_requirements == [str(comfyui.path)] * manager_requirements


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_cm_cli_updates_comfyui_at_once(core, custom_nodes, comfyui):  # noqa: F811
    out = io.StringIO()
    update_comfyui = cm_cli_function('update_comfyui', {'core': core, 'comfy_path': str(comfyui.path), 'print': lambda text: out.write(text)})

    update_comfyui()

    assert out.getvalue() == 'ComfyUI is updated.'
    assert at(comfyui, 'master')
    assert comfyui.ran == ['zz-comfyui==4.0']
    assert scripts(comfyui) == []


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_snapshot_restore_leaves_the_commit_of_comfyui(core, custom_nodes, comfyui, monkeypatch, tmp_path):  # noqa: F811
    before = state(comfyui)
    snapshot = tmp_path / 'snapshot.json'
    snapshot.write_text(json.dumps({'comfyui': git(comfyui.remote, 'rev-parse', 'v0.3.61'), 'git_custom_nodes': {}, 'cnr_custom_nodes': {},
                                    'file_custom_nodes': []}))
    monkeypatch.setattr(core.manager_util, 'restore_pip_snapshot', lambda *args, **kwargs: [], raising=False)
    reload(core)

    asyncio.run(core.restore_snapshot(str(snapshot)))

    assert state(comfyui) == before


@pytest.fixture
def configuration(core):  # noqa: F811
    return core.get_config, core.write_config


def config_of(path):
    config = configparser.ConfigParser(strict=False, interpolation=None)
    config.read(path)
    return dict(config['default'])


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('version, policy', [('v0.3.60', 'stable-comfyui'), ('nightly', 'nightly-comfyui')])
def test_a_switch_carried_out_by_the_start_writes_its_update_policy_and_nothing_else_of_the_configuration(
        configuration, core, custom_nodes, reservations, comfyui, monkeypatch, tmp_path, version, policy):  # noqa: F811
    config = tmp_path / 'config.ini'
    config.write_text('[default]\npreview_method = taesd\nupdate_policy = nightly-comfyui\nsecurity_level = weak\nnetwork_mode = private\n'
                      'use_uv = False\nfile_logging = False\nchannel_url = https://example.invalid/channel\ndb_mode = local\n')
    before = config_of(config)
    monkeypatch.setattr(core.context, 'manager_config_path', str(config))
    monkeypatch.setattr(core, 'cached_config', None)
    monkeypatch.setattr(core, 'get_config', configuration[0])
    monkeypatch.setattr(core, 'write_config', configuration[1])
    reservations.request(KEY, reservations.Plan('switch-comfyui', {'version': version}))

    assert apply_reserved(core, monkeypatch)[0] == 0

    assert config_of(config) == {**before, 'update_policy': policy}


def detached_at_a_release(comfyui, level_with_the_remote):
    if level_with_the_remote:
        git(comfyui.path, 'fetch', '-q', 'origin')
        git(comfyui.path, 'reset', '-q', '--hard', 'origin/master')
    git(comfyui.path, 'checkout', '-q', '--detach', 'v0.3.59')


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('action, detached', [
    (('update-comfyui', {'stable': False}), True), (('update-comfyui', {'stable': True}), False), (('switch-comfyui', {'version': 'nightly'}), True),
], ids=['a nightly update of a ComfyUI detached at a release', 'a release update', 'a switch to nightly'])
def test_an_update_or_switch_of_comfyui_whose_remote_cannot_be_fetched_leaves_comfyui_as_it_was(
        core, custom_nodes, reservations, comfyui, monkeypatch, action, detached):  # noqa: F811
    if detached:
        detached_at_a_release(comfyui, False)
    before = state(comfyui)
    unreachable(comfyui)
    reservations.request(KEY, reservations.Plan(*action))

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, results[KEY]['status']) == (1, 'error')
    assert state(comfyui) == before
    assert comfyui.ran == comfyui.written == comfyui.manager_requirements == []


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_nightly_update_of_comfyui_detached_at_a_release_installs_the_requirements_of_the_branch_it_moves_to(
        core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    detached_at_a_release(comfyui, True)
    reservations.request(KEY, reservations.Plan('update-comfyui', {'stable': False}))

    assert apply_reserved(core, monkeypatch)[2] == {KEY: {'kind': 'update-comfyui', 'status': 'success', 'msg': 'nightly'}}

    assert (at(comfyui, 'master'), git(comfyui.path, 'rev-parse', '--abbrev-ref', 'HEAD')) == (True, 'master')
    assert comfyui.ran == ['zz-comfyui==4.0']
    assert comfyui.manager_requirements == [str(comfyui.path)]


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('action, detached', [
    (('switch-comfyui', {'version': 'nightly'}), False),
    (('update-comfyui', {'stable': False}), True),
], ids=['a switch to nightly', 'an update of a ComfyUI detached at a release'])
def test_comfyui_goes_to_nightly_on_the_default_branch_of_the_remote_it_fetches(core, custom_nodes, reservations, comfyui,  # noqa: F811
                                                                               monkeypatch, action, detached):
    fork = comfyui.path.parent / 'fork.git'
    subprocess.run(['git', 'clone', '-q', '--bare', str(comfyui.remote), str(fork)], check=True, capture_output=True)
    git(fork, 'branch', 'my-default', 'v0.3.59')
    git(fork, 'symbolic-ref', 'HEAD', 'refs/heads/my-default')
    git(comfyui.path, 'remote', 'rename', 'origin', 'upstream')
    git(comfyui.path, 'remote', 'add', 'origin', str(fork))
    git(comfyui.path, 'fetch', '-q', 'origin')
    git(comfyui.path, 'remote', 'set-head', 'origin', '-a')
    if detached:
        detached_at_a_release(comfyui, False)
    reservations.request(KEY, reservations.Plan(*action))

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, results[KEY]['status']) == (0, 'success'), results
    assert (at(comfyui, 'master'), git(comfyui.path, 'rev-parse', '--abbrev-ref', 'HEAD')) == (True, 'master')


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_release_update_of_comfyui_detached_at_an_older_release_whose_master_is_at_the_newest_one_moves_to_it(
        core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    git(comfyui.path, 'fetch', '-q', '--tags', 'origin')
    git(comfyui.path, 'checkout', '-q', '--detach', 'v0.3.59')
    git(comfyui.path, 'branch', '-q', '-f', 'master', 'v0.3.61')
    reservations.request(KEY, reservations.Plan('update-comfyui', {'stable': True}))

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, said) == (0, ['1/1 [ UPDATED ] /comfyui'])
    assert results[KEY] == {'kind': 'update-comfyui', 'status': 'success', 'msg': 'v0.3.61'}
    assert at(comfyui, 'v0.3.61')
    assert comfyui.ran == ['zz-comfyui==3.0']
    assert comfyui.manager_requirements == [str(comfyui.path)]


@pytest.mark.parametrize('core', ['glob'], indirect=True)
def test_an_update_task_whose_stable_is_null_reserves_the_release_update(core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    assert ask_update(core, monkeypatch, None) == ('success', 'success')

    assert reserved_file(reservations)['actions'] == [{'key': KEY, 'kind': 'update-comfyui', 'params': {'stable': True}}]


def test_a_switch_of_comfyui_to_nightly_is_reserved(core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    before = state(comfyui)

    assert ask_switch(core, monkeypatch, 'nightly') == succeeded(core)

    assert reservations.view() == {KEY: {'kind': 'switch-comfyui', 'version': 'nightly'}}
    assert state(comfyui) == before


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_switch_that_the_start_refuses_leaves_the_update_policy(core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    reservations.request(KEY, reservations.Plan('switch-comfyui', {'version': 'v9.9.9'}))

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, results[KEY]) == (1, {'kind': 'switch-comfyui', 'status': 'error', 'msg': 'Unknown ComfyUI version: v9.9.9'})
    assert comfyui.written == comfyui.ran == []


MOVED_PAST = ("ComfyUI moved since the switch to {version} was scheduled, and the switch would now move it to an older version. "
              "Schedule it again.")
A_LOCAL_COMMIT = [('checkout', '-q', '-b', 'local'), ('commit', '-q', '--allow-empty', '-m', 'local')]


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('at_first, version, moved, carried_out', [
    ('v0.3.59', 'v0.3.60', [('fetch', '-q', '--tags', 'origin'), ('checkout', '-q', 'v0.3.61')], False),
    ('v0.3.59', 'v0.3.60', A_LOCAL_COMMIT, True),
    ('v0.3.60', 'v0.3.59', [], True),
    ('v0.3.59', 'v0.3.60', [], True),
], ids=['comfyui moved past the version', 'comfyui moved and the version is still newer', 'comfyui did not move',
        'comfyui did not move, to a newer version'])
def test_a_scheduled_switch_of_comfyui_is_not_carried_out_when_comfyui_moved_past_the_version(
        core, custom_nodes, reservations, comfyui, monkeypatch, at_first, version, moved, carried_out):  # noqa: F811
    git(comfyui.path, 'checkout', '-q', at_first)
    reservations.request(KEY, core.check_switch_comfyui(version))
    for command in moved:
        git(comfyui.path, *command)
    before = state(comfyui)

    code, said, results = apply_reserved(core, monkeypatch)

    assert results == {KEY: {'kind': 'switch-comfyui', 'status': 'success' if carried_out else 'error',
                             'msg': version if carried_out else MOVED_PAST.format(version=version)}}
    assert (state(comfyui) != before, code) == (carried_out, 0 if carried_out else 1)


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('at_first, version, carried_out', [('v0.3.60', 'v0.3.59', False), ('v0.3.59', 'v0.3.60', True)],
                         ids=['to an older version', 'to a newer version'])
def test_a_scheduled_switch_of_comfyui_without_the_commit_it_was_scheduled_at_is_taken_as_one_comfyui_may_have_moved_past(
        core, custom_nodes, reservations, comfyui, monkeypatch, at_first, version, carried_out):  # noqa: F811
    git(comfyui.path, 'checkout', '-q', at_first)
    reservations.request(KEY, reservations.Plan('switch-comfyui', {'version': version}))

    results = apply_reserved(core, monkeypatch)[2]

    assert results == {KEY: {'kind': 'switch-comfyui', 'status': 'success' if carried_out else 'error',
                             'msg': version if carried_out else MOVED_PAST.format(version=version)}}


NO_MASTER = {
    'a clone of a release tag': lambda path: (git(path, 'checkout', '-q', '--detach', 'v0.3.59'), git(path, 'branch', '-q', '-D', 'master')),
    'a local branch named otherwise': lambda path: git(path, 'branch', '-q', '-m', 'master', 'main'),
}


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('action, ref, requirement, policy', [
    (('switch-comfyui', {'version': 'nightly'}), 'master', 'zz-comfyui==4.0', ['nightly-comfyui']),
    (('update-comfyui', {'stable': False}), 'master', 'zz-comfyui==4.0', []),
    (('update-comfyui', {'stable': True}), 'v0.3.61', 'zz-comfyui==3.0', []),
], ids=['a switch to nightly', 'a nightly update', 'a release update'])
@pytest.mark.parametrize('without', list(NO_MASTER))
def test_comfyui_without_a_local_master_branch_is_updated_and_switched(
        core, custom_nodes, reservations, comfyui, monkeypatch, action, ref, requirement, policy, without):  # noqa: F811
    NO_MASTER[without](comfyui.path)
    reservations.request(KEY, reservations.Plan(*action))

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, results[KEY]['status']) == (0, 'success'), results
    assert at(comfyui, ref)
    assert comfyui.ran == [requirement]
    assert comfyui.written == policy


@pytest.mark.parametrize('without', list(NO_MASTER))
def test_a_release_update_of_comfyui_without_a_local_master_branch_is_reserved(core, custom_nodes, reservations, comfyui, monkeypatch,  # noqa: F811
                                                                              without):
    NO_MASTER[without](comfyui.path)

    ask_update(core, monkeypatch, True)

    assert reservations.view() == UPDATE


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.skipif(os.name == 'nt', reason='a symbolic link needs a privilege on Windows')
def test_a_switch_carried_out_by_the_start_writes_the_update_policy_through_a_linked_configuration(
        configuration, core, custom_nodes, reservations, comfyui, monkeypatch, tmp_path):  # noqa: F811
    target = tmp_path / 'shared' / 'config.ini'
    target.parent.mkdir()
    target.write_text('[default]\nupdate_policy = nightly-comfyui\nsecurity_level = weak\n')
    link = tmp_path / 'config.ini'
    os.symlink(target, link)
    monkeypatch.setattr(core.context, 'manager_config_path', str(link))
    monkeypatch.setattr(core, 'cached_config', None)
    monkeypatch.setattr(core, 'get_config', configuration[0])
    monkeypatch.setattr(core, 'write_config', configuration[1])
    reservations.request(KEY, reservations.Plan('switch-comfyui', {'version': 'v0.3.60'}))

    assert apply_reserved(core, monkeypatch)[0] == 0

    assert os.path.islink(link)
    assert config_of(target) == {'update_policy': 'stable-comfyui', 'security_level': 'weak'}


def a_release_whose_second_requirement_fails(core, comfyui, monkeypatch):  # noqa: F811
    commit(comfyui.remote, 'zz-a==1.0\nzz-bad==1.0\nzz-c==1.0', 'v0.3.62')
    git(comfyui.path, 'fetch', '-q', '--tags', 'origin')

    def run_script(cmd, cwd='.'):
        comfyui.ran.append(cmd[-1])
        if cmd[-1] == 'zz-bad==1.0' and not comfyui.index_has_zz_bad:
            raise subprocess.CalledProcessError(1, cmd)
        name, _, version = cmd[-1].partition('==')
        comfyui.installed[core.manager_util.normalize_pip_name(name)] = version
        return 0
    comfyui.index_has_zz_bad = False
    monkeypatch.setattr(core.manager_funcs, 'run_script', run_script)


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('action, said, policy, manager_requirements', [
    (('update-comfyui', {'stable': True}), 'ComfyUI is updated to v0.3.62', [], 1),
    (('switch-comfyui', {'version': 'v0.3.62'}), 'ComfyUI is switched to v0.3.62', ['stable-comfyui'], 0),
], ids=['an update', 'a switch'])
def test_a_requirement_of_comfyui_that_fails_leaves_the_others_installed_and_fails_the_action(
        core, custom_nodes, reservations, comfyui, monkeypatch, action, said, policy, manager_requirements):  # noqa: F811
    a_release_whose_second_requirement_fails(core, comfyui, monkeypatch)
    reservations.request(KEY, reservations.Plan(*action))

    code, _, results = apply_reserved(core, monkeypatch)

    assert code == 1
    assert results[KEY]['status'] == 'error'
    assert results[KEY]['msg'] == f"{said}, but these of its requirements could not be installed: zz-bad==1.0"
    assert at(comfyui, 'v0.3.62')
    assert comfyui.ran == ['zz-a==1.0', 'zz-bad==1.0', 'zz-c==1.0']
    assert comfyui.written == policy
    assert len(comfyui.manager_requirements) == manager_requirements


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('stable, updated', [(True, 'v0.3.62'), (False, 'nightly')], ids=['to the newest release', 'nightly'])
def test_an_update_of_comfyui_that_is_scheduled_again_installs_the_requirements_that_could_not_be_installed(
        core, custom_nodes, reservations, comfyui, monkeypatch, stable, updated):  # noqa: F811
    a_release_whose_second_requirement_fails(core, comfyui, monkeypatch)

    def start():
        reservations.request(KEY, reservations.Plan('update-comfyui', {'stable': stable}))
        result = apply_reserved(core, monkeypatch)[2][KEY]
        started = (result['status'], result['msg'], list(comfyui.ran))
        comfyui.ran.clear()
        return started

    could_not = "these of its requirements could not be installed: zz-bad==1.0"
    assert start() == ('error', f"ComfyUI is updated to {updated}, but {could_not}", ['zz-a==1.0', 'zz-bad==1.0', 'zz-c==1.0'])
    assert start() == ('error', f"ComfyUI is already up to date, but {could_not}", ['zz-bad==1.0'])
    comfyui.index_has_zz_bad = True
    assert start() == ('success', updated, ['zz-bad==1.0'])
    assert start() == ('skip', 'ComfyUI is already up to date.', [])
    assert at(comfyui, 'v0.3.62')
    assert len(comfyui.manager_requirements) == 1


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_cm_cli_update_of_comfyui_whose_requirement_fails_installs_the_others_and_says_which_failed(core, custom_nodes, comfyui, monkeypatch):  # noqa: F811
    a_release_whose_second_requirement_fails(core, comfyui, monkeypatch)
    out = io.StringIO()
    update_comfyui = cm_cli_function('update_comfyui', {'core': core, 'comfy_path': str(comfyui.path), 'print': lambda text: out.write(text)})

    update_comfyui()

    assert out.getvalue() == 'ComfyUI is updated, but these of its requirements could not be installed: zz-bad==1.0'
    assert at(comfyui, 'master')
    assert comfyui.ran == ['zz-a==1.0', 'zz-bad==1.0', 'zz-c==1.0']


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_nightly_update_of_comfyui_on_a_branch_its_remote_does_not_have_fails_and_leaves_the_branch(
        core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    git(comfyui.path, 'checkout', '-q', '-b', 'solo')
    before = state(comfyui)
    reservations.request(KEY, reservations.Plan('update-comfyui', {'stable': False}))

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, results[KEY]['status']) == (1, 'error')
    assert state(comfyui) == before


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('detached', [True, False], ids=['detached at a release', 'on its branch'])
def test_a_nightly_update_of_comfyui_whose_pull_fails_leaves_head_where_it_was(core, custom_nodes, reservations, comfyui, monkeypatch, detached):  # noqa: F811
    if detached:
        git(comfyui.path, 'checkout', '-q', '--detach', 'v0.3.59')
    before = state(comfyui)

    def pull(path):
        raise RuntimeError('the pull failed')
    monkeypatch.setattr(core, 'git_pull', pull)
    reservations.request(KEY, reservations.Plan('update-comfyui', {'stable': False}))

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, results[KEY]['status']) == (1, 'error')
    assert state(comfyui) == before
    assert comfyui.ran == []


def tracking_a_working_upstream_while_origin_cannot_be_reached(comfyui):
    git(comfyui.path, 'remote', 'add', 'upstream', str(comfyui.remote))
    git(comfyui.path, 'fetch', '-q', 'upstream')
    git(comfyui.path, 'branch', '-q', '--set-upstream-to=upstream/master', 'master')
    unreachable(comfyui)


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('action, ref, requirement', [
    (('update-comfyui', {'stable': True}), 'v0.3.61', 'zz-comfyui==3.0'),
    (('update-comfyui', {'stable': False}), 'master', 'zz-comfyui==4.0'),
    (('switch-comfyui', {'version': 'nightly'}), 'master', 'zz-comfyui==4.0'),
], ids=['a release update', 'a nightly update', 'a switch to nightly'])
def test_comfyui_is_fetched_from_the_remote_its_master_tracks(core, custom_nodes, reservations, comfyui, monkeypatch, action, ref, requirement):  # noqa: F811
    tracking_a_working_upstream_while_origin_cannot_be_reached(comfyui)
    reservations.request(KEY, reservations.Plan(*action))

    code, said, results = apply_reserved(core, monkeypatch)

    assert (code, results[KEY]['status']) == (0, 'success'), results
    assert at(comfyui, ref)
    assert comfyui.ran == [requirement]


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_release_update_of_comfyui_fetches_once(core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    fetched = []
    fetch = core.git.Remote.fetch
    monkeypatch.setattr(core.git.Remote, 'fetch', lambda self, *args, **kwargs: fetched.append(self.name) or fetch(self, *args, **kwargs))
    reservations.request(KEY, reservations.Plan('update-comfyui', {'stable': True}))

    assert apply_reserved(core, monkeypatch)[2][KEY] == {'kind': 'update-comfyui', 'status': 'success', 'msg': 'v0.3.61'}

    assert fetched == ['origin']


def test_a_switch_of_comfyui_to_nightly_without_a_remote_is_refused_and_reserves_nothing(core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    git(comfyui.path, 'remote', 'remove', 'origin')

    answer = ask_switch(core, monkeypatch, 'nightly')

    assert answer == (('ComfyUI has no remote to switch from', 'error') if core.__name__.endswith('glob.manager_core') else 400)
    assert reservations.view() == {}


def test_a_switch_of_comfyui_to_a_tag_needs_no_remote(core, custom_nodes, reservations, comfyui, monkeypatch):  # noqa: F811
    git(comfyui.path, 'remote', 'remove', 'origin')

    assert ask_switch(core, monkeypatch, 'v0.3.60') == succeeded(core)

    assert reservations.view() == {KEY: {'kind': 'switch-comfyui', 'version': 'v0.3.60'}}


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_an_update_of_comfyui_that_fails_at_the_start_without_a_word_has_the_terminal_log_as_its_reason(core, custom_nodes, reservations, comfyui,  # noqa: F811
                                                                                                          monkeypatch):
    reservations.request(KEY, reservations.Plan('update-comfyui', {'stable': False}))
    monkeypatch.setattr(core, 'update_path', lambda repo_path: (_ for _ in ()).throw(TimeoutError()))

    assert apply_reserved(core, monkeypatch)[2] == {KEY: {'kind': 'update-comfyui', 'status': 'error', 'msg': 'The terminal log has the reason.'}}


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
def test_a_fetch_that_meets_a_dubious_owner_marks_the_repository_safe_and_fetches_again(core, comfyui, monkeypatch):  # noqa: F811
    fetched, ran = [], []

    def fetch():
        fetched.append(True)
        if len(fetched) == 1:
            raise core.git.GitCommandError(['git', 'fetch'], 128, stderr="fatal: detected dubious ownership in repository")
    monkeypatch.setattr(core.subprocess, 'run', lambda cmd, **kwargs: ran.append(cmd))

    core.fetch_remote(str(comfyui.path), SimpleNamespace(fetch=fetch))

    assert len(fetched) == 2
    assert ran == [['git', 'config', '--global', '--add', 'safe.directory', str(comfyui.path).replace('\\', '/')]]


@pytest.mark.parametrize('core', ['legacy'], indirect=True)
@pytest.mark.parametrize('action', [('update-comfyui', {'stable': True}), ('update-comfyui', {'stable': False}),
                                    ('switch-comfyui', {'version': 'nightly'})], ids=['a release update', 'a nightly update', 'a switch to nightly'])
def test_a_fetch_of_comfyui_that_fails_says_why(core, custom_nodes, reservations, comfyui, monkeypatch, action):  # noqa: F811
    reservations.request(KEY, reservations.Plan(*action))
    unreachable(comfyui)

    assert apply_reserved(core, monkeypatch)[2][KEY] == {
        'kind': action[0], 'status': 'error', 'msg': f"fatal: '{comfyui.path.parent / 'nowhere'}' does not appear to be a git repository"}


def test_the_versions_of_comfyui_say_why_its_fetch_failed(core, custom_nodes, comfyui, caplog):  # noqa: F811
    unreachable(comfyui)

    core.get_comfyui_versions()

    failed = [record.getMessage() for record in caplog.records if record.getMessage().startswith('[ComfyUI-Manager] Failed to fetch ComfyUI')]
    assert len(failed) == 1 and f"'{comfyui.path.parent / 'nowhere'}'" in failed[0], failed


@pytest.mark.parametrize('core', ['glob'], indirect=True)
@pytest.mark.parametrize('version, status', [('v0.3.61', 200), ('nightly', 200), ('v0.3.59', 403)],
                         ids=['a newer release', 'nightly', 'an older release'])
def test_a_scheduled_switch_of_comfyui_is_canceled_on_the_glob_server_wherever_the_queue_could_schedule_it(
        core, custom_nodes, reservations, comfyui, monkeypatch, version, status):  # noqa: F811
    git(comfyui.path, 'checkout', '-q', 'v0.3.60')
    core.get_config()['security_level'] = 'strong'
    routes = glob_routes(core, monkeypatch, security_utils=import_glob_security_utils())

    assert cancel_of(reservations, routes['cancel_reserved'], ('switch-comfyui', {'version': version})) == (status, [] if status == 200 else ['a-key'])
