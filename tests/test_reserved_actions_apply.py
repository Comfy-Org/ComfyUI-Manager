import os
import re
from pathlib import Path

import pytest

from test_check_update_server import A_NODEPACK_WHOSE_ORIGIN_IS_GONE, CLONE_AT_THE_TIP, NOTHING_MOVED, ON_DISK, run
from test_reserved_actions_server import RESERVED
from test_uninstall_deferred_deletion import LOCKED, PUT_OFF, locked_by_permissions, restart

APPLY = '''
import io, typer
from datetime import datetime, timedelta, timezone
from typing import List, Optional

def reserved_file(*actions):
    path = pathlib.Path(core.manager_startup_script_path) / 'reserved-actions.json'
    path.write_text(json.dumps({'version': 1, 'actions': [{'key': key, 'kind': kind, 'params': params} for key, kind, params in actions]}))
    return path

def cm_cli_command(name, **namespace):
    out = io.StringIO()
    tree = ast.parse((pathlib.Path(manager_core.__file__).parent.parent / 'cm-cli.py').read_text(encoding='utf-8'))
    found = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name
             or isinstance(node, ast.Assign) and any(getattr(x, 'id', None) == 'APPLIED_LABELS' for x in node.targets)]
    for node in found:
        node.decorator_list = []
    scope = {'typer': typer, 'List': List, 'Optional': Optional, 'datetime': datetime, 'timezone': timezone, 'asyncio': asyncio, 'traceback': __import__('traceback'), 'os': os, 'json': json, 'git': __import__('git'),
             'core': core, 'unified_manager': manager, 'comfy_path': tmp,
             'manager_util': SimpleNamespace(PIPFixer=lambda *args: SimpleNamespace(fix_broken=lambda: None), get_installed_packages=lambda: {}),
             'cmd_ctx': SimpleNamespace(no_deps=False, channel='default', mode='cache', set_user_directory=lambda directory: None,
                                        update_custom_nodes_dirs=lambda directories: None, set_channel_mode=lambda channel, mode: reload()),
             'print': lambda *objects, **kwargs: core.print(*objects, file=out, **kwargs), **namespace}
    exec(compile(ast.Module(found, []), 'cm-cli.py', 'exec'), scope)
    return scope[name], lambda: [' '.join(line.split()) for line in out.getvalue().splitlines() if line.strip()]

def apply(*actions):
    command, lines = cm_cli_command('apply_reserved')
    try:
        command(str(reserved_file(*actions)), None, None, False)
        code = 0
    except typer.Exit as exit:
        code = exit.exit_code
    results = pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json'
    if not results.exists():
        return {'lines': lines(), 'code': code, 'results': None}
    applied = json.loads(results.read_text())
    assert datetime.fromisoformat(applied['applied_at']).utcoffset() == timedelta(0), applied['applied_at']
    return {'lines': lines(), 'code': code, 'results': applied['results']}

def install_of(name, version, repo_url=None):
    return (name, 'install', {'id': name, 'version': version, 'channel': 'default', 'mode': 'cache', 'repo_url': repo_url, 'skip_post_install': False})

def reserved_scripts():
    path = pathlib.Path(core.manager_startup_script_path) / 'install-scripts.txt'
    return [ast.literal_eval(line) for line in path.read_text().splitlines()] if path.exists() else []

def scripts_run_at_once():
    import cm_global
    cm_global.pip_blacklist, cm_global.pip_downgrade_blacklist, cm_global.pip_overrides = set(), [], {}
    del manager.execute_install_script
    core.manager_util.PIPFixer = lambda *args: SimpleNamespace(fix_broken=lambda: None)
    core.manager_util.get_installed_packages = lambda renew=False: {}
    ran = []
    core.manager_funcs.run_script = lambda cmd, cwd='.', env=None: ran.append(cmd[-1]) or 0
    return ran

def head(path):
    return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=path, check=True, capture_output=True, text=True).stdout.strip()
'''


def apply(body, tmp=None):
    return run(ON_DISK + APPLY + body, tmp)


def done(key, kind):
    return {key: {'kind': kind, 'status': 'success', 'msg': ''}}


def test_an_install_of_an_unknown_nodepack_clones_it():
    data = apply('''
url = origin('zz-ok')
emit({**apply(install_of('zz-ok', 'unknown', url)), 'on disk': on_disk()})
''')
    assert data == {'lines': ['1/1 [ INSTALLED ] zz-ok'], 'code': 0, 'results': done('zz-ok', 'install'), 'on disk': ['zz-ok']}


def test_an_install_of_the_nightly_clones_the_repository_that_was_checked():
    data = apply('''
origin('ComfyUI-Foo')
reload()
emit({**apply(install_of('comfyui-foo', 'nightly', FOO_URL)), 'git': (nodes / 'comfyui-foo' / '.git').is_dir()})
''')
    assert data == {'lines': ['1/1 [ INSTALLED ] comfyui-foo'], 'code': 0, 'results': done('comfyui-foo', 'install'), 'git': True}


def test_an_install_of_a_registry_version_downloads_it():
    data = apply('''
reload()
registry_api()
emit({**apply(install_of('comfyui-foo', '1.0.1')), 'installed': the_new_installation(nodes / 'comfyui-foo')})
''')
    assert data == {'lines': ['1/1 [ INSTALLED ] comfyui-foo'], 'code': 0, 'results': done('comfyui-foo', 'install'), 'installed': True}


def test_the_flagged_policy_is_checked_again_when_the_start_installs():
    data = apply('''
reload()
registry_api(status='NodeVersionStatusFlagged')
emit({**apply(install_of('comfyui-foo', '1.0.1')), 'downloaded': core.manager_downloader.download_url.called, 'on disk': on_disk()})
''')
    assert data['code'] == 1
    assert data['results']['comfyui-foo']['status'] == 'error'
    assert data['results']['comfyui-foo']['msg'] == data['lines'][-1]
    assert data['lines'][0] == "ERROR: An error occurred while carrying out the reserved install of 'comfyui-foo'."
    assert [data['downloaded'], data['on disk']] == [False, []]


def test_a_reinstall_replaces_the_folder():
    data = apply('''
folder = a_users_folder('comfyui-foo')
reload()
registry_api()
emit({**apply(('comfyui-foo', 'reinstall', {'id': 'comfyui-foo', 'version': '1.0.1', 'channel': 'default', 'mode': 'cache', 'repo_url': None})),
      'installed': the_new_installation(folder), 'settings': (folder / 'my_settings.json').exists()})
''')
    assert data == {'lines': ['1/1 [REINSTALLED] comfyui-foo'], 'code': 0, 'results': done('comfyui-foo', 'reinstall'),
                    'installed': True, 'settings': False}


@pytest.mark.parametrize('kind, before, after', [
    ('uninstall', "pack('comfyui-foo', 'comfyui-foo', tracking=True)", []),
    ('disable', "pack('comfyui-foo', 'comfyui-foo', tracking=True)", ['.disabled']),
    ('enable', "pack('.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)", ['.disabled', 'comfyui-foo']),
])
def test_the_folder_of_the_nodepack_is_moved_or_deleted(kind, before, after):
    params = {'id': 'comfyui-foo', 'version': '1.0.0'} if kind == 'enable' else {'id': 'comfyui-foo', 'is_unknown': False}
    data = apply(f'''
{before}
reload()
emit({{**apply(('comfyui-foo', {kind!r}, {params!r})), 'on disk': on_disk()}})
''')
    label = {'uninstall': '[UNINSTALLED]', 'disable': '[ DISABLED ]', 'enable': '[ ENABLED ]'}[kind]
    assert data == {'lines': [f'1/1 {label} comfyui-foo'], 'code': 0, 'results': done('comfyui-foo', kind), 'on disk': after}


def test_an_update_of_a_git_nodepack_pulls_it():
    data = apply('''
a_clone_one_commit_behind('zz-up')
reload()
behind = head(nodes / 'zz-up')
emit({**apply(('zz-up', 'update', {'id': 'zz-up', 'version': 'unknown'})),
      'moved': head(nodes / 'zz-up') != behind, 'at the remote': head(nodes / 'zz-up') == head(origins / 'zz-up')})
''')
    assert data == {'lines': ['1/1 [ UPDATED ] zz-up'], 'code': 0, 'results': done('zz-up', 'update'), 'moved': True, 'at the remote': True}


def test_an_update_of_a_git_nodepack_with_nothing_new_is_a_skip():
    data = apply('''
url = origin('zz-up')
subprocess.run(['git', 'clone', '-q', url, str(nodes / 'zz-up')], check=True)
reload()
emit(apply(('zz-up', 'update', {'id': 'zz-up', 'version': 'unknown'})))
''')
    assert data == {'lines': ['1/1 [ SKIPPED ]: zz-up => Up to date'], 'code': 0,
                    'results': {'zz-up': {'kind': 'update', 'status': 'skip', 'msg': 'Up to date'}}}


# the start finds the nodepack by the address of its origin, so the origin that is gone keeps the name of the folder
ORIGIN_IS_GONE = '''
subprocess.run(['git', 'remote', 'set-url', 'origin', str(pathlib.Path(tmp) / 'gone' / 'zz-gone')], cwd=nodes / 'zz-gone', check=True)
'''
GIT_SAYS_THE_ORIGIN_IS_GONE = "Failed to fetch: <tmp>/custom_nodes/zz-gone / fatal: '<tmp>/gone/zz-gone' does not appear to be a git repository"


@pytest.mark.parametrize('clone', [CLONE_AT_THE_TIP, "a_clone_one_commit_behind('zz-gone')"],
                         ids=['last-fetch-at-the-commit', 'last-fetch-ahead-of-the-commit'])
def test_an_update_of_a_git_nodepack_whose_fetch_fails_has_the_message_of_git_as_its_result_and_changes_nothing(clone):
    data = run(A_NODEPACK_WHOSE_ORIGIN_IS_GONE.replace('CLONE', clone) + APPLY + ORIGIN_IS_GONE + '''
applied = apply(('zz-gone', 'update', {'id': 'zz-gone', 'version': 'unknown'}))
emit({'code': applied['code'], 'results': {key: without_tmp(result) for key, result in applied['results'].items()}, **nothing_moved()})
''')
    assert data == {'code': 1, 'results': {'zz-gone': {'kind': 'update', 'status': 'error', 'msg': GIT_SAYS_THE_ORIGIN_IS_GONE}}, **NOTHING_MOVED}


def test_an_update_of_a_git_nodepack_whose_fetch_fails_again_after_safe_directory_has_the_message_of_git_of_the_second_fetch():
    data = run(A_NODEPACK_WHOSE_ORIGIN_IS_GONE.replace('CLONE', CLONE_AT_THE_TIP) + APPLY + ORIGIN_IS_GONE + '''
import git
fetch = git.Remote.fetch

def dubious_once(remote, *args, **kwargs):
    git.Remote.fetch = fetch
    raise git.GitCommandError(['git', 'fetch'], 128, "fatal: detected dubious ownership in repository at 'zz-gone'")

git.Remote.fetch = dubious_once
applied = apply(('zz-gone', 'update', {'id': 'zz-gone', 'version': 'unknown'}))
safe = subprocess.run(['git', 'config', '--global', '--get-all', 'safe.directory'], capture_output=True, text=True).stdout.splitlines()
emit({'results': {key: without_tmp(result) for key, result in applied['results'].items()}, 'safe.directory': [without_tmp(path) for path in safe],
      **nothing_moved()})
''')
    assert data == {'results': {'zz-gone': {'kind': 'update', 'status': 'error', 'msg': GIT_SAYS_THE_ORIGIN_IS_GONE}},
                    'safe.directory': ['<tmp>/custom_nodes/zz-gone'], **NOTHING_MOVED}


def test_an_update_of_a_clone_on_a_branch_that_its_remote_does_not_have_fails_and_leaves_its_commit():
    data = apply('''
subprocess.run(['git', 'clone', '-q', origin('zz-local'), str(nodes / 'zz-local')], check=True)
subprocess.run(['git', 'checkout', '-q', '-b', 'zz-local-work'], cwd=nodes / 'zz-local', check=True)
reload()
before = head(nodes / 'zz-local')
applied = apply(('zz-local', 'update', {'id': 'zz-local', 'version': 'unknown'}))
emit({'code': applied['code'], 'results': applied['results'], 'same': head(nodes / 'zz-local') == before})
''')
    assert data == {'code': 1, 'results': {'zz-local': {'kind': 'update', 'status': 'error', 'msg': 'Not updatable branch: zz-local-work'}}, 'same': True}


def test_an_update_of_a_registry_version_switches_it_at_once():
    data = apply('''
folder = pack('comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
reload()
registry_api()
core.manager_downloader.basic_download_url = core.manager_downloader.download_url
emit({**apply(('comfyui-foo', 'update', {'id': 'comfyui-foo', 'version': '1.0.0'})),
      'installed': the_new_installation(folder), 'reserved scripts': reserved_scripts()})
''')
    assert data == {'lines': ['1/1 [ UPDATED ] comfyui-foo'], 'code': 0, 'results': done('comfyui-foo', 'update'),
                    'installed': True, 'reserved scripts': []}


NIGHTLY_FOO = "pack('comfyui-foo', 'comfyui-foo', git_url=FOO_URL)"
REGISTRY_FOO = "pack('comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)"
UNKNOWN_BAR = "pack('ComfyUI-Bar', git_url=BAR_URL)"


@pytest.mark.parametrize('key, version, setup', [
    ('comfyui-foo', 'nightly', ''), ('comfyui-foo', '1.0.0', ''),
    ('comfyui-foo', '1.0.0', NIGHTLY_FOO), ('comfyui-foo', 'nightly', REGISTRY_FOO),
    ('comfyui-foo', 'unknown', REGISTRY_FOO), ('comfyui-foo', 'unknown', NIGHTLY_FOO),
    ('ComfyUI-Bar', '1.0.0', UNKNOWN_BAR), ('ComfyUI-Bar', 'nightly', UNKNOWN_BAR),
], ids=['nightly-nothing-enabled', 'registry-nothing-enabled',
        'registry-nightly-enabled', 'nightly-registry-enabled',
        'unknown-registry-enabled', 'unknown-nightly-enabled', 'registry-unknown-enabled', 'nightly-unknown-enabled'])
def test_an_update_of_a_nodepack_that_is_not_enabled_as_asked_is_refused(key, version, setup):
    data = apply(f'''
{setup}
reload()
registry_api()
before = on_disk()
emit({{'check': (lambda outcome: ['Plan', outcome.params] if isinstance(outcome, core.Plan) else [outcome.result, outcome.msg])(manager.check_update({key!r}, {version!r})),
       **apply(({key!r}, 'update', {{'id': {key!r}, 'version': {version!r}}})), 'unchanged': on_disk() == before}})
''')
    refusal = f'Update not available: {key}@{version}'
    assert [data['check'], data['results'], data['unchanged']] == [
        [False, refusal], {key: {'kind': 'update', 'status': 'error', 'msg': refusal}}, True]



@pytest.mark.parametrize('key, version, setup', [('comfyui-foo', '1.0.0', REGISTRY_FOO), ('comfyui-foo', 'nightly', NIGHTLY_FOO),
                                                  ('ComfyUI-Bar', 'unknown', UNKNOWN_BAR)], ids=['registry', 'nightly', 'unknown'])
def test_an_update_of_an_enabled_nodepack_whose_folder_is_gone_is_not_available(key, version, setup):
    data = apply(f'''
{setup}
reload()
registry_api()
__import__('shutil').rmtree(nodes / {key!r})
outcome = manager.check_update({key!r})
result = manager.unified_update({key!r})
emit({{'check': [isinstance(outcome, core.Plan), outcome.msg if not isinstance(outcome, core.Plan) else None],
       'answer': [result.action, result.result, result.msg], 'downloaded': core.manager_downloader.download_url.called, 'on disk': on_disk()}})
''')
    refusal = f'Update not available: {key}@{version}'
    assert data == {'check': [False, refusal], 'answer': ['update', False, refusal], 'downloaded': False, 'on disk': []}


def test_a_version_switch_of_an_enabled_nodepack_whose_folder_is_gone_is_refused():
    data = apply(f'''
{REGISTRY_FOO}
reload()
registry_api()
core.manager_downloader.basic_download_url = core.manager_downloader.download_url
__import__('shutil').rmtree(nodes / 'comfyui-foo')
outcome = asyncio.run(manager.check_install('comfyui-foo', '1.0.1'))
result = asyncio.run(manager.install_by_id('comfyui-foo', '1.0.1'))
emit({{'check': [isinstance(outcome, core.Plan), outcome.msg if not isinstance(outcome, core.Plan) else None],
       'answer': [result.action, result.result, result.msg], 'downloaded': core.manager_downloader.download_url.called, 'on disk': on_disk()}})
''')
    refusal = 'Specified active node not exists: comfyui-foo'
    assert data == {'check': [False, refusal], 'answer': ['install', False, refusal], 'downloaded': False, 'on disk': []}


SECOND_FOLDER = {
    'uninstall': ("pack('comfyui-foo', 'comfyui-foo', tracking=True); in_the_second_folder('comfyui-foo')",
                  {'id': 'comfyui-foo', 'is_unknown': False}, '[UNINSTALLED]', []),
    'disable': ("pack('comfyui-foo', 'comfyui-foo', tracking=True); in_the_second_folder('comfyui-foo')",
                {'id': 'comfyui-foo', 'is_unknown': False}, '[ DISABLED ]', ['.disabled', '.disabled/comfyui-foo@1_0_1']),
    'enable': ("pack('.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True); in_the_second_folder('.disabled')",
               {'id': 'comfyui-foo', 'version': '1.0.0'}, '[ ENABLED ]', ['.disabled', 'comfyui-foo']),
    'update': ("a_clone_one_commit_behind('zz-up'); in_the_second_folder('zz-up')", {'id': 'zz-up', 'version': 'unknown'}, '[ UPDATED ]', ['zz-up']),
    'fix': ("pack('comfyui-foo', 'comfyui-foo', tracking=True); (nodes / 'comfyui-foo' / 'requirements.txt').write_text('a-requirement'); "
            "in_the_second_folder('comfyui-foo')", {'id': 'comfyui-foo', 'version': '1.0.1'}, '[ FIXED ]', ['comfyui-foo']),
}


@pytest.mark.parametrize('kind', SECOND_FOLDER)
def test_the_start_carries_out_an_action_on_a_nodepack_of_another_custom_nodes_folder(kind):
    setup, params, label, after = SECOND_FOLDER[kind]
    key = params['id']
    data = apply(f'''
second = pathlib.Path(tmp) / 'more_custom_nodes'
second.mkdir()
folder_paths = sys.modules['folder_paths']
folder_paths.folder_names_and_paths = {{'custom_nodes': ([str(nodes), str(second)], set())}}
folder_paths.get_folder_paths = lambda name: folder_paths.folder_names_and_paths[name][0]

def in_the_second_folder(name):
    __import__('shutil').move(str(nodes / name), str(second / name))

{setup}
reload()
ran = scripts_run_at_once() if {kind!r} == 'fix' else None
the_folders_of_the_server = folder_paths.get_folder_paths('custom_nodes')
folder_paths.folder_names_and_paths = {{'custom_nodes': ([str(nodes)], set())}}
cm_cli = ast.parse((pathlib.Path(core.__file__).parent.parent / 'cm-cli.py').read_text(encoding='utf-8'))
method = next(node for cls in cm_cli.body if isinstance(cls, ast.ClassDef) for node in cls.body
              if isinstance(node, ast.FunctionDef) and node.name == 'update_custom_nodes_dirs')
scope = {{'os': os}}
exec(compile(ast.Module([method], []), 'cm-cli.py', 'exec'), scope)
command, lines = cm_cli_command('apply_reserved', cmd_ctx=SimpleNamespace(
    no_deps=False, channel='default', mode='cache', set_user_directory=lambda directory: None,
    update_custom_nodes_dirs=lambda directories: scope['update_custom_nodes_dirs'](None, directories),
    set_channel_mode=lambda channel, mode: reload()))
try:
    command(str(reserved_file(({key!r}, {kind!r}, {params!r}))), None, the_folders_of_the_server, False)
except typer.Exit:
    pass
emit({{'lines': lines(), 'in the second folder': sorted(path.relative_to(second).as_posix() for path in second.rglob('*')
                                                       if path.parent in (second, second / '.disabled')), 'ran': ran}})
''')
    assert data == {'lines': [f'1/1 {label} {key}'], 'in the second folder': after, 'ran': ['a-requirement'] if kind == 'fix' else None}


def test_a_fix_runs_the_install_script_at_once():
    data = apply('''
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
(folder / 'requirements.txt').write_text('a-requirement\\n')
reload()
ran = scripts_run_at_once()
emit({**apply(('comfyui-foo', 'fix', {'id': 'comfyui-foo', 'version': '1.0.1'})), 'ran': ran, 'reserved scripts': reserved_scripts()})
''')
    assert data == {'lines': ['1/1 [ FIXED ] comfyui-foo'], 'code': 0, 'results': done('comfyui-foo', 'fix'),
                    'ran': ['a-requirement'], 'reserved scripts': []}


def test_an_install_by_git_url_clones_with_the_url_of_the_request():
    data = apply('''
url = origin('zz-url')
emit({**apply(('zz-url', 'install', {'id': 'zz-url', 'version': 'unknown', 'url': url})), 'on disk': on_disk()})
''')
    assert data == {'lines': ['1/1 [ INSTALLED ] zz-url'], 'code': 0, 'results': {'zz-url': {**done('zz-url', 'install')['zz-url'], 'git_url': True}},
                    'on disk': ['zz-url']}



def test_an_install_by_the_git_url_of_a_registry_nodepack_whose_nightly_is_disabled_enables_the_nightly():
    data = apply('''
pack('.disabled/comfyui-foo@nightly', git_url=FOO_URL)
reload()
result = asyncio.run(core.gitclone_install(FOO_URL))
emit({'answer': [result.action, result.result, result.msg], 'listing': listing(), 'enabled': manager.active_nodes['comfyui-foo'][0]})
''')
    assert data == {'answer': ['enable', True, None], 'listing': ['comfyui-foo'], 'enabled': 'nightly'}


def test_the_results_file_tells_what_was_carried_out_before_the_start_broke_off():
    data = apply('''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()

def broken():
    raise RuntimeError('pip is broken')

command, lines = cm_cli_command('apply_reserved', manager_util=SimpleNamespace(PIPFixer=lambda *args: SimpleNamespace(fix_broken=broken),
                                                                              get_installed_packages=lambda: {}))
try:
    command(str(reserved_file(('comfyui-foo', 'disable', {'id': 'comfyui-foo', 'is_unknown': False}))), None, None, False)
    raised = None
except RuntimeError as exc:
    raised = str(exc)
results = pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json'
emit({'raised': raised, 'results': json.loads(results.read_text())['results'] if results.exists() else None})
''')
    assert data == {'raised': 'pip is broken', 'results': done('comfyui-foo', 'disable')}


def test_a_failed_action_does_not_stop_the_actions_after_it():
    data = apply('''
url = origin('zz-ok')
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
emit(json.loads(json.dumps({**apply(install_of('zz-ok', 'unknown', url), install_of('zz-gone', 'unknown', listed('zz-gone')),
                                    ('comfyui-foo', 'disable', {'id': 'comfyui-foo', 'is_unknown': False})),
                            'on disk': on_disk(), 'disabled': sorted(x.name for x in (nodes / '.disabled').iterdir())}).replace(tmp, '<tmp>')))
''')
    assert data['code'] == 1
    assert list(data['results']) == ['zz-ok', 'zz-gone', 'comfyui-foo']
    assert [x['status'] for x in data['results'].values()] == ['success', 'error', 'success']
    assert data['results']['zz-gone']['msg'] == "fatal: '<tmp>/origins/zz-gone' does not appear to be a git repository"
    assert data['lines'][0] == '1/3 [ INSTALLED ] zz-ok'
    assert "ERROR: An error occurred while carrying out the reserved install of 'zz-gone'." in data['lines']
    assert data['lines'][-1] == '3/3 [ DISABLED ] comfyui-foo'
    assert [data['on disk'], data['disabled']] == [['.disabled', 'zz-ok'], ['comfyui-foo@1_0_1']]


def test_an_install_by_git_url_that_fails_at_the_start_has_what_git_said_and_is_marked_as_one_by_git_url():
    data = apply('''
results = apply(('zz-gone', 'install', {'id': 'zz-gone', 'version': 'unknown', 'url': 'https://github.com/example/zz-gone'}),
                install_of('zz-also-gone', 'unknown', listed('zz-also-gone')))['results']
emit(json.loads(json.dumps(results).replace(tmp, '<tmp>')))
''')
    assert data == {'zz-gone': {'kind': 'install', 'status': 'error', 'git_url': True,
                                'msg': "fatal: '<tmp>/origins/zz-gone' does not appear to be a git repository"},
                    'zz-also-gone': {'kind': 'install', 'status': 'error',
                                     'msg': "fatal: '<tmp>/origins/zz-also-gone' does not appear to be a git repository"}}


def test_the_results_file_tells_the_time_of_the_start_in_seconds_and_every_message_as_text():
    data = apply('''
url = origin('zz-ok')
subprocess.run(['git', 'clone', '-q', origin('zz-tip'), str(nodes / 'zz-tip')], check=True)
reload()
apply(install_of('zz-ok', 'unknown', url), ('zz-tip', 'update', {'id': 'zz-tip', 'version': 'unknown'}),
      ('comfyui-bar', 'enable', {'id': 7, 'version': '1.0.0'}))
emit(json.loads((pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json').read_text()))
''')
    assert re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00', data['applied_at']), data['applied_at']
    assert {key: [x['status'], type(x['msg']).__name__] for key, x in data['results'].items()} == {
        'zz-ok': ['success', 'str'], 'zz-tip': ['skip', 'str'], 'comfyui-bar': ['error', 'str']}
    assert data['results']['zz-ok']['msg'] == ''


def test_an_action_that_raises_is_an_error_of_its_nodepack_only():
    data = apply('''
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
emit(apply(('comfyui-bar', 'enable', {'id': 7, 'version': '1.0.0'}), ('comfyui-foo', 'disable', {'id': 'comfyui-foo', 'is_unknown': False})))
''')
    assert data['code'] == 1
    assert data['results']['comfyui-bar'] == {'kind': 'enable', 'status': 'error', 'msg': "'int' object has no attribute 'lower'"}
    assert data['results']['comfyui-foo']['status'] == 'success'


@pytest.mark.parametrize('content, reason', [
    ('{"version": 1, "actions": [', 'Expecting value: line 1 column 28 (char 27)'),
    ('{"version": 2, "actions": []}', "unknown version of '<reserved>': 2"),
], ids=['not json', 'an unknown version'])
def test_a_reservation_file_that_cannot_be_read_is_set_aside_by_the_apply_and_reported_once(content, reason):
    data = apply(f'''
command, lines = cm_cli_command('apply_reserved')
path = pathlib.Path(core.manager_startup_script_path) / 'reserved-actions.json'
path.write_text({content!r})
try:
    command(str(path), None, None, False)
    code = 0
except typer.Exit as exit:
    code = exit.exit_code
report = json.loads((pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json').read_text())
emit(json.loads(json.dumps({{'lines': lines(), 'code': code, 'results': report['results'], 'unreadable': report.get('unreadable'),
      'left': sorted(x.name for x in path.parent.iterdir())}}).replace(str(path), '<reserved>')))
''')
    assert data == {'lines': [f"The scheduled actions could not be read, so they were not carried out and are set aside as 'reserved-actions.unreadable.json': {reason}"],
                    'code': 1, 'results': {}, 'unreadable': {'file': 'reserved-actions.unreadable.json', 'reason': reason},
                    'left': ['reserved-actions.unreadable.json']}


HELD_RESERVATIONS = '''
path = pathlib.Path(core.manager_startup_script_path) / 'reserved-actions.json'
path.write_text('{"version": 1, "actions": [')
replace = os.replace
def held(source, target):
    if str(source) == str(path):
        raise PermissionError(13, 'The process cannot access the file because it is being used by another process', str(source))
    return replace(source, target)
os.replace = held
'''


def test_a_reservation_file_that_can_be_neither_read_nor_set_aside_stays_and_the_apply_writes_no_report():
    data = apply(HELD_RESERVATIONS + '''
command, lines = cm_cli_command('apply_reserved')
try:
    command(str(path), None, None, False)
    raised = None
except typer.Exit as exit:
    raised = f'exit {exit.exit_code}'
except OSError as error:
    raised = type(error).__name__
emit({'raised': raised, 'reported': (pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json').exists(),
      'left': sorted(x.name for x in path.parent.iterdir()), 'content': path.exists() and path.read_text()})
''')
    assert data == {'raised': 'PermissionError', 'reported': False, 'left': ['reserved-actions.json'], 'content': '{"version": 1, "actions": ['}


def test_a_start_whose_reservation_file_can_be_neither_read_nor_set_aside_keeps_it_and_does_not_restart():
    data = run(ON_DISK + APPLY + START + HELD_RESERVATIONS + '''
import contextlib
said = io.StringIO()
ran = []
with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
    start = start_with_cm_cli(ran)
emit({'ran': ran, 'reported': (pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json').exists(),
      'left': sorted(x.name for x in path.parent.iterdir()), 'content': path.exists() and path.read_text(), 'restarts': start['script_executed'],
      'said': said.getvalue().splitlines()})
''')
    assert {key: data[key] for key in ('ran', 'reported', 'left', 'content', 'restarts')} == {
        'ran': ['apply-reserved'], 'reported': False, 'left': ['reserved-actions.json'], 'content': '{"version": 1, "actions": [', 'restarts': False}
    assert "[ComfyUI-Manager] The reserved nodepack actions were not carried out, so they stay reserved." in data['said']


@locked_by_permissions
def test_an_uninstall_that_is_put_off_is_an_error_that_names_the_folders_left_to_the_start():
    data = apply(LOCKED + '''
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
locked(folder)
applied = apply(('comfyui-foo', 'uninstall', {'id': 'comfyui-foo', 'is_unknown': False}))
folder.chmod(0o755)
emit({**applied, 'reserved scripts': reserved_scripts(), 'folder': str(folder)})
''')
    assert data['code'] == 1
    assert data['results'] == {'comfyui-foo': {'kind': 'uninstall', 'status': 'error', 'msg': PUT_OFF + data['folder'], 'deletions_put_off': [data['folder']]}}
    assert data['reserved scripts'] == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', data['folder']]]


UNINSTALLED = {'kind': 'uninstall', 'status': 'success', 'msg': '', 'deletions_put_off': ['<folder>']}


@pytest.mark.parametrize('left_by_an_earlier_start, held_at_the_starts, result', [
    (False, [False], UNINSTALLED),
    (False, [True], {'kind': 'uninstall', 'status': 'error', 'msg': PUT_OFF + '<folder>', 'deletions_put_off': ['<folder>']}),
    (False, [True, False], UNINSTALLED),
    (True, [False], UNINSTALLED),
], ids=['the same start deletes it', 'it stays', 'a later start deletes it', 'an earlier start left the same deletion'])
def test_a_scheduled_uninstall_whose_deletion_the_apply_puts_off_is_reported_as_what_the_starts_did(left_by_an_earlier_start, held_at_the_starts, result):
    data = apply(f'''
import shutil, platform, subprocess
sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
from test_version_switch_old_files import startup_functions
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
if {left_by_an_earlier_start}:
    core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(folder)])
rmtree = core.manager_util.force_rmtree
def held(path):
    if str(path) == str(folder):
        raise PermissionError(13, 'The process cannot access the file because it is being used by another process', str(path))
    return rmtree(path)
core.manager_util.force_rmtree = held
apply(('comfyui-foo', 'uninstall', {{'id': 'comfyui-foo', 'is_unknown': False}}))
report = pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json'
script = pathlib.Path(core.manager_startup_script_path) / 'install-scripts.txt'
for held_at_the_start in {held_at_the_starts}:
    startup = startup_functions(lambda name, module: sys.modules.__setitem__(name, module), script_list_path=str(script), shutil=shutil,
                                platform=platform, subprocess=subprocess, script_executed=False, json=json, reserved_actions_result_path=str(report),
                                manager_util=SimpleNamespace(force_rmtree=held if held_at_the_start else rmtree),
                                folder_paths=SimpleNamespace(get_folder_paths=lambda name: [str(nodes)]))
    startup['execute_startup_script']()
emit({{'result': json.loads(report.read_text().replace(str(folder), '<folder>'))['results']['comfyui-foo'],
       'folder': folder.exists()}})
''')
    assert data == {'result': result, 'folder': held_at_the_starts[-1]}


START = f'''
import locale, types
sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
from test_prestartup_reserved_actions import PRESTARTUP, is_step

def start_with_cm_cli(ran):
    command, lines = cm_cli_command('apply_reserved')

    def process_wrap(cmd, cwd, handler=None, env=None):
        ran.append(cmd[2])
        try:
            command(cmd[3], None, None, False)
        except typer.Exit as exit:
            return exit.exit_code
        except Exception:
            traceback.print_exc()
            return 1
        return 0

    cli_args = types.ModuleType('comfy.cli_args')
    cli_args.args = SimpleNamespace(listen='127.0.0.1')
    sys.modules['comfy'], sys.modules['comfy.cli_args'] = types.ModuleType('comfy'), cli_args
    scripts = pathlib.Path(core.manager_startup_script_path)
    start = {{'os': os, 'sys': sys, 'locale': locale, '_has_system_user_api': True, 'process_wrap': process_wrap,
              'restore_snapshot_path': str(scripts / 'restore-snapshot.json'), 'reserved_actions_path': str(scripts / 'reserved-actions.json'),
              'reserved_actions_result_path': str(pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json'),
              'script_list_path': str(scripts / 'install-scripts.txt'), 'comfy_path': tmp, 'custom_nodes_base_path': str(nodes),
              'cm_cli_path': 'cm-cli.py', 'default_conf': {{}}, 'execute_startup_script': lambda: ran.append('install-scripts.txt'),
              'manager_util': SimpleNamespace(is_loopback_listener=lambda listen: True),
              'folder_paths': SimpleNamespace(__file__=str(nodes.parent / 'folder_paths.py'), get_user_directory=lambda: tmp, get_folder_paths=lambda name: [str(nodes)])}}
    steps = [node for node in ast.parse(PRESTARTUP.read_text(encoding='utf-8')).body if is_step(node)]
    exec(compile(ast.Module(body=steps, type_ignores=[]), str(PRESTARTUP), 'exec'), start)
    return start
'''


def test_a_fix_scheduled_through_the_queue_and_carried_out_by_the_start_runs_the_requirements_and_the_install_script_and_keeps_the_files():
    data = run(ON_DISK + RESERVED + APPLY + START + '''
folder = pack('comfyui-foo', 'comfyui-foo', tracking=True)
(folder / 'requirements.txt').write_text('some-package==1.0\\n')
(folder / 'install.py').write_text('')
before = {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*') if path.is_file()}
reload()
ran = scripts_run_at_once()
asked = reports(('fix', ('row', 'comfyui-foo', '1.0.1')))[-1]['nodepack_result']['row']
start = start_with_cm_cli(ran)
scripts = pathlib.Path(core.manager_startup_script_path)
emit({'asked': asked, 'results': json.loads((pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json').read_text())['results'],
      'ran': ran, 'files kept': {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*') if path.is_file()} == before,
      'left': sorted(x.name for x in scripts.iterdir()), 'restarts': start['script_executed']})
''')
    assert data == {'asked': 'success', 'results': done('comfyui-foo', 'fix'), 'ran': ['apply-reserved', 'some-package==1.0', 'install.py'],
                    'files kept': True, 'left': [], 'restarts': True}


CLI = '''
def cm_cli(name):
    return cm_cli_function(name, {'asyncio': asyncio, 'sys': sys, 'core': core, 'unified_manager': manager, 'git_utils': core.git_utils,
                                  'cmd_ctx': SimpleNamespace(no_deps=False, channel='default', mode='cache'),
                                  'print': lambda *objects, **kwargs: None})
'''


def test_cm_cli_update_switches_a_registry_version_at_once():
    data = apply(CLI + '''
folder = pack('comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
reload()
registry_api()
core.manager_downloader.basic_download_url = core.manager_downloader.download_url
result = cm_cli('update_node')('comfyui-foo')
emit({'installed': the_new_installation(folder), 'reserved scripts': reserved_scripts(), 'post update': result.postinstall()})
''')
    assert data == {'installed': True, 'reserved scripts': [], 'post update': True}


@pytest.mark.parametrize('command, target', [
    ("cm_cli('fix_node')('comfyui-foo')", "pack('comfyui-foo', 'comfyui-foo', tracking=True)"),
    ("cm_cli('install_node')(url)", "url = origin('zz-url')"),
], ids=['fix', 'install by git url'])
def test_cm_cli_runs_the_install_script_at_once_also_on_windows(command, target):
    data = apply(CLI + f'''
{target}
folder = nodes / ('comfyui-foo' if 'fix' in {command!r} else 'zz-url')
reload()
for place in [folder] if folder.exists() else [origins / 'zz-url']:
    (place / 'requirements.txt').write_text('a-requirement\\n')
    (place / 'install.py').write_text('')
if not folder.exists():
    subprocess.run(['git', 'add', '.'], cwd=origins / 'zz-url', check=True)
    subprocess.run(['git', 'commit', '-q', '-m', 'requirements and install script'], cwd=origins / 'zz-url', check=True)
ran = scripts_run_at_once()
core.platform.system = lambda: 'Windows'
{command}
emit({{'ran': ran, 'reserved scripts': reserved_scripts()}})
''')
    assert data == {'ran': ['a-requirement', 'install.py'], 'reserved scripts': []}


def test_cm_cli_clear_removes_the_reserved_actions():
    data = apply('''
ctx = type('Ctx', (), {name: cm_cli_function(name, {'os': os, 'core': core}, class_name='Ctx')
                       for name in ('get_startup_scripts_path', 'get_restore_snapshot_path', 'get_reserved_actions_path')})
path = reserved_file(('zz-ok', 'uninstall', {'id': 'zz-ok', 'is_unknown': True}))
cm_cli_function('cancel', {'os': os, 'cmd_ctx': ctx})()
emit(path.exists())
''')
    assert data is False


def test_the_start_clones_a_git_url_with_a_user_part_and_no_printed_line_or_result_shows_it():
    data = apply('''
import contextlib
origin('zz-url')
said = io.StringIO()
with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
    applied = apply(('zz-url', 'install', {'id': 'zz-url', 'version': 'unknown', 'url': 'https://someone:a-token@github.com/example/zz-url'}),
                    ('zz-gone', 'install', {'id': 'zz-gone', 'version': 'unknown', 'url': 'https://someone:a-token@github.com/example/zz-gone'}))
emit({**applied, 'said': said.getvalue(), 'results file': (pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json').read_text(),
      'on disk': on_disk()})
''')
    assert [x['status'] for x in data['results'].values()] == ['success', 'error']
    assert data['on disk'] == ['zz-url']
    assert 'a-token' not in '\n'.join(data['lines']) + data['said'] + data['results file']


@locked_by_permissions
def test_an_install_that_the_start_carries_out_survives_a_deletion_that_cm_cli_put_off(monkeypatch, tmp_path):
    data = apply(LOCKED + '''
folder = pack('comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
reload()
locked(folder)
cm_cli_function('uninstall_node', {'unified_manager': manager, 'print': lambda *objects, **kwargs: None})('comfyui-foo')
put_off = reserved()
folder.chmod(0o755)
registry_api()
core.manager_downloader.basic_download_url = core.manager_downloader.download_url
emit({**apply(install_of('comfyui-foo', '1.0.1')), 'put off': put_off, 'folder': str(folder), **restart_data()})
''', tmp_path)
    assert data['put off'] == [['comfyui-foo', '#LAZY-DELETE-NODEPACK', data['folder']]]
    assert data['results'] == done('comfyui-foo', 'install')

    assert restart(monkeypatch, data) == []
    assert '1.0.1' in Path(data['folder'], 'pyproject.toml').read_text()


@pytest.mark.skipif(os.name == 'nt', reason="POSIX file modes")
def test_the_reservation_file_and_the_results_file_can_be_read_only_by_their_owner():
    data = apply('''
os.umask(0o022)
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
core.request_reserved_action('comfyui-foo', manager.check_disable('comfyui-foo', False))
reservations = pathlib.Path(core.manager_startup_script_path) / core.RESERVED_ACTIONS_FILE
mode_of_reservations = oct(reservations.stat().st_mode & 0o777)
apply(('comfyui-foo', 'disable', {'id': 'comfyui-foo', 'is_unknown': False}))
results = pathlib.Path(core.manager_files_path) / core.RESERVED_ACTIONS_RESULT_FILE
emit([mode_of_reservations, oct(results.stat().st_mode & 0o777)])
''')
    assert data == ['0o600', '0o600']


def test_a_results_file_that_cannot_be_written_whole_leaves_the_one_before():
    data = apply('''
results = pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json'
results.write_text('{"applied_at": "2026-12-09T10:00:00+00:00", "results": {}}')
before = results.read_bytes()
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
dump = json.dump

def disk_full(obj, file, **kwargs):
    file.write('{"applied_at": ')
    raise OSError(28, 'No space left on device')

json.dump = disk_full
try:
    apply(('comfyui-foo', 'disable', {'id': 'comfyui-foo', 'is_unknown': False}))
    raised = None
except OSError as exc:
    raised = exc.strerror
json.dump = dump
emit({'raised': raised, 'kept': results.read_bytes() == before})
''')
    assert data == {'raised': 'No space left on device', 'kept': True}


@pytest.mark.parametrize('skip_post_install, ran', [(True, []), (False, ['a-requirement'])], ids=['enable mode', 'install'])
def test_an_install_runs_the_install_script_unless_it_was_asked_without(skip_post_install, ran):
    data = apply(f'''
url = origin('zz-ok')
(origins / 'zz-ok' / 'requirements.txt').write_text('a-requirement\\n')
subprocess.run(['git', 'add', '.'], cwd=origins / 'zz-ok', check=True)
subprocess.run(['git', 'commit', '-q', '-m', 'requirements'], cwd=origins / 'zz-ok', check=True)
ran = scripts_run_at_once()
applied = apply(('zz-ok', 'install', {{'id': 'zz-ok', 'version': 'unknown', 'channel': 'default', 'mode': 'cache', 'repo_url': url, 'skip_post_install': {skip_post_install}}}))
emit({{'status': applied['results']['zz-ok']['status'], 'ran': ran, 'on disk': on_disk()}})
''')
    assert data == {'status': 'success', 'ran': ran, 'on disk': ['zz-ok']}


def test_the_actions_that_the_start_did_not_reach_are_reported_as_failed_with_the_reason():
    data = apply('''
def the_registry_cache_is_broken(channel, mode):
    raise json.JSONDecodeError('Expecting value', '', 0)

command, lines = cm_cli_command('apply_reserved', cmd_ctx=SimpleNamespace(
    no_deps=False, channel='default', mode='cache', set_user_directory=lambda directory: None,
    update_custom_nodes_dirs=lambda directories: None, set_channel_mode=the_registry_cache_is_broken))
try:
    command(str(reserved_file(('comfyui-foo', 'uninstall', {'id': 'comfyui-foo', 'is_unknown': False}),
                              ('zz-new', 'install', {'id': 'zz-new', 'version': 'unknown', 'url': 'https://github.com/example/zz-new'}))),
            None, None, False)
except json.JSONDecodeError:
    pass
emit(json.loads((pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json').read_text())['results'])
''')
    reason = 'Expecting value: line 1 column 1 (char 0)'
    assert data == {'comfyui-foo': {'kind': 'uninstall', 'status': 'error', 'msg': reason},
                    'zz-new': {'kind': 'install', 'status': 'error', 'msg': reason, 'git_url': True}}


def test_a_flagged_switch_that_the_start_refuses_leaves_the_installed_version_as_it_is():
    data = apply('''
folder = pack('comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)
before = files(folder)
reload()
registry_api(status='NodeVersionStatusFlagged')
result = apply(install_of('comfyui-foo', '1.0.1'))
emit({'status': result['results']['comfyui-foo']['status'], 'unchanged': files(folder) == before,
      'downloaded': core.manager_downloader.download_url.called, 'on disk': on_disk()})
''')
    assert data == {'status': 'error', 'unchanged': True, 'downloaded': False, 'on disk': ['comfyui-foo']}
