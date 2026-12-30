"""Installing every missing nodepack of a workflow in one shot from the CLI (#2256).

``deps-in-workflow`` already lists the packs a workflow needs and whether each
one is installed, but it cannot act on that list. The ``--install-missing``
flag installs the packs still marked ``not-installed`` through the same
``install_node`` path as the ``install`` command, resolving a pack's CNR id
when the registry knows its repository and falling back to the repository
URL otherwise. Installed and disabled packs are left alone. Single-file
``.py`` packs are not git repositories, so they are skipped with a manual
install notice and reported as incomplete. Install failures still attempt
the remaining packs and the pip repair, then exit nonzero.
"""

import ast
import pathlib

from test_snapshot_restore_pins import run

ROOT = pathlib.Path(__file__).resolve().parent.parent

PACKS = '''
import ast, io, json, os, sys
from typing_extensions import Annotated, List, Optional
import typer
from rich.console import Console

installed_calls = []
shown_versions = []

def fake_install(spec, **kwargs):
    installed_calls.append((spec, kwargs.get('cnt_msg', '')))

def cm_cli(*names):
    found = [node for node in ast.parse(pathlib.Path('cm-cli.py').read_text(encoding='utf-8')).body if isinstance(node, ast.FunctionDef)
             and node.name in names]
    assert [node.name for node in found] == list(names), [node.name for node in found]
    for node in found:
        node.decorator_list = []
    out = io.StringIO()
    scope = {'typer': typer, 'List': List, 'Annotated': Annotated, 'Optional': Optional, 'asyncio': asyncio,
             'os': os, 'json': json, 'print': Console(file=out, width=1000, color_system=None).print,
             'cmd_ctx': Mock(mode='local', channel='default'), 'unified_manager': manager, 'core': core,
             'manager_util': manager_util, 'comfy_path': str(nodes), 'install_node': fake_install, 'sys': sys,
             'show_versions': lambda name: shown_versions.append(name)}
    exec(compile(ast.Module(body=found, type_ignores=[]), 'cm-cli.py', 'exec'), scope)
    return scope, out

manager.get_cnr_by_repo = lambda url: {'id': 'aaa-cnr'} if url.endswith('zzz-cnr') else None

CUSTOM_NODES = {
    'https://github.com/owner/have': {'state': 'installed', 'hash': '-'},
    'https://github.com/owner/off': {'state': 'disabled', 'hash': '-'},
    'https://github.com/owner/git-pack': {'state': 'not-installed', 'hash': '-'},
    'https://github.com/owner/zzz-cnr': {'state': 'not-installed', 'hash': '-'},
}
'''


def test_missing_specs_are_only_not_installed_and_prefer_cnr_ids():
    result = run(PACKS + '''
scope, out = cm_cli('missing_workflow_specs')
print(json.dumps(scope['missing_workflow_specs'](CUSTOM_NODES)))
''')

    assert result == ['aaa-cnr', 'https://github.com/owner/git-pack']


def test_install_missing_installs_each_missing_pack_once():
    result = run(PACKS + '''
scope, out = cm_cli('missing_workflow_specs', 'install_missing_workflow_packs')
installed, incomplete = scope['install_missing_workflow_packs'](CUSTOM_NODES)
print(json.dumps({'installed': installed, 'incomplete': incomplete, 'calls': installed_calls}))
''')

    assert result['installed'] == ['aaa-cnr', 'https://github.com/owner/git-pack']
    assert result['incomplete'] == []
    assert [call[0] for call in result['calls']] == result['installed']


def test_install_missing_with_nothing_missing_installs_nothing():
    result = run(PACKS + '''
scope, out = cm_cli('missing_workflow_specs', 'install_missing_workflow_packs')
present = {'https://github.com/owner/have': {'state': 'installed', 'hash': '-'}}
installed, incomplete = scope['install_missing_workflow_packs'](present)
print(json.dumps({'installed': installed, 'incomplete': incomplete, 'calls': installed_calls}))
''')

    assert result == {'installed': [], 'incomplete': [], 'calls': []}


def test_deps_in_workflow_install_missing_flag_installs_after_writing():
    result = run(PACKS + '''
states = {'https://github.com/owner/zzz-cnr': 'not-installed',
          'https://github.com/owner/have': 'installed',
          'https://github.com/owner/git-pack': 'not-installed'}
core.extract_nodes_from_workflow = AsyncMock(return_value=(set(states), set()))
core.simple_check_custom_node = lambda url: states[url]
manager_util.get_installed_packages = lambda: []
manager_util.PIPFixer = lambda *a, **k: type('Fixer', (), {'fix_broken': lambda self: None})()
workflow = pathlib.Path(tmp) / 'wf.json'
workflow.write_text('{}', encoding='utf-8')
output = pathlib.Path(tmp) / 'deps.json'
scope, out = cm_cli('missing_workflow_specs', 'install_missing_workflow_packs', 'deps_in_workflow')
scope['deps_in_workflow'](workflow=str(workflow), output=str(output), channel=None, mode=None, user_directory=None, install_missing=True)
print(json.dumps({'deps': json.loads(output.read_text(encoding='utf-8')), 'calls': installed_calls}))
''')

    assert result['deps']['custom_nodes'] == {
        url: {'state': state, 'hash': '-'} for url, state in [
            ('https://github.com/owner/zzz-cnr', 'not-installed'),
            ('https://github.com/owner/have', 'installed'),
            ('https://github.com/owner/git-pack', 'not-installed'),
        ]
    }
    assert [call[0] for call in result['calls']] == ['aaa-cnr', 'https://github.com/owner/git-pack']


def test_deps_in_workflow_without_flag_installs_nothing():
    result = run(PACKS + '''
states = {'https://github.com/owner/git-pack': 'not-installed'}
core.extract_nodes_from_workflow = AsyncMock(return_value=(set(states), set()))
core.simple_check_custom_node = lambda url: states[url]
workflow = pathlib.Path(tmp) / 'wf.json'
workflow.write_text('{}', encoding='utf-8')
output = pathlib.Path(tmp) / 'deps.json'
scope, out = cm_cli('missing_workflow_specs', 'install_missing_workflow_packs', 'deps_in_workflow')
scope['deps_in_workflow'](workflow=str(workflow), output=str(output), channel=None, mode=None, user_directory=None)
print(json.dumps({'calls': installed_calls}))
''')

    assert result == {'calls': []}


def test_deps_in_workflow_declares_the_install_missing_option():
    tree = ast.parse((ROOT / 'cm-cli.py').read_text(encoding='utf-8'))
    fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'deps_in_workflow')

    assert 'install_missing' in [arg.arg for arg in fn.args.args]
    assert '--install-missing' in ast.dump(fn)


def test_install_missing_skips_single_file_specs():
    result = run(PACKS + '''
nodes = dict(CUSTOM_NODES)
nodes['https://raw.githubusercontent.com/owner/single/main/single.py'] = {'state': 'not-installed', 'hash': '-'}
scope, out = cm_cli('missing_workflow_specs', 'install_missing_workflow_packs')
missing, incomplete = scope['install_missing_workflow_packs'](nodes)
print(json.dumps({'missing': missing, 'incomplete': incomplete, 'calls': installed_calls, 'out': out.getvalue()}))
''')

    assert result['missing'] == ['aaa-cnr', 'https://github.com/owner/git-pack', 'https://raw.githubusercontent.com/owner/single/main/single.py']
    assert result['incomplete'] == ['https://raw.githubusercontent.com/owner/single/main/single.py']
    assert [call[0] for call in result['calls']] == ['aaa-cnr', 'https://github.com/owner/git-pack']
    assert 'install it manually' in result['out']


def test_install_missing_attempts_rest_and_reports_failures():
    result = run(PACKS + '''
def flaky_install(spec, **kwargs):
    installed_calls.append((spec, kwargs.get('cnt_msg', ''), kwargs.get('exit_on_fail')))
    if spec == 'aaa-cnr':
        raise SystemExit(1)
scope, out = cm_cli('missing_workflow_specs', 'install_missing_workflow_packs')
scope['install_node'] = flaky_install
missing, incomplete = scope['install_missing_workflow_packs'](CUSTOM_NODES)
print(json.dumps({'missing': missing, 'incomplete': incomplete, 'calls': installed_calls}))
''')

    assert result['missing'] == ['aaa-cnr', 'https://github.com/owner/git-pack']
    assert result['incomplete'] == ['aaa-cnr']
    assert [call[0] for call in result['calls']] == result['missing']
    assert all(call[2] is True for call in result['calls'])


def test_deps_in_workflow_exits_nonzero_after_pip_repair_on_failure():
    result = run(PACKS + '''
fixed = []
def failing_install(spec, **kwargs):
    installed_calls.append((spec, kwargs.get('cnt_msg', '')))
    raise SystemExit(1)
states = {'https://github.com/owner/git-pack': 'not-installed'}
core.extract_nodes_from_workflow = AsyncMock(return_value=(set(states), set()))
core.simple_check_custom_node = lambda url: states[url]
manager_util.get_installed_packages = lambda: []
manager_util.PIPFixer = lambda *a, **k: type('Fixer', (), {'fix_broken': lambda self: fixed.append(True)})()
workflow = pathlib.Path(tmp) / 'wf.json'
workflow.write_text('{}', encoding='utf-8')
output = pathlib.Path(tmp) / 'deps.json'
scope, out = cm_cli('missing_workflow_specs', 'install_missing_workflow_packs', 'deps_in_workflow')
scope['install_node'] = failing_install
code = None
try:
    scope['deps_in_workflow'](workflow=str(workflow), output=str(output), channel=None, mode=None, user_directory=None, install_missing=True)
except SystemExit as e:
    code = e.code
print(json.dumps({'code': code, 'fixed': fixed, 'calls': installed_calls, 'deps_exists': output.exists()}))
''')

    assert result == {'code': 1, 'fixed': [True], 'calls': [['https://github.com/owner/git-pack', '[1/1]']], 'deps_exists': True}


def test_install_missing_attempts_rest_after_an_install_exception():
    result = run(PACKS + '''
def exploding_install(spec, **kwargs):
    installed_calls.append((spec, kwargs.get('cnt_msg', '')))
    if spec == 'aaa-cnr':
        raise OSError('network down')
scope, out = cm_cli('missing_workflow_specs', 'install_missing_workflow_packs')
scope['install_node'] = exploding_install
missing, incomplete = scope['install_missing_workflow_packs'](CUSTOM_NODES)
print(json.dumps({'missing': missing, 'incomplete': incomplete, 'calls': installed_calls, 'out': out.getvalue()}))
''')

    assert result['missing'] == ['aaa-cnr', 'https://github.com/owner/git-pack']
    assert result['incomplete'] == ['aaa-cnr']
    assert [call[0] for call in result['calls']] == result['missing']
    assert 'network down' in result['out']


def test_install_node_exits_on_failed_cnr_install_when_exit_on_fail():
    result = run(PACKS + '''
manager.resolve_node_spec = lambda spec: (spec, None, False)
manager.install_by_id = AsyncMock(return_value=core.ManagedResult('install-cnr').fail('not available'))
manager.cnr_map = {'aaa-cnr': {}}
scope, out = cm_cli('install_node')
code = None
try:
    scope['install_node']('aaa-cnr', exit_on_fail=True)
except SystemExit as e:
    code = e.code
print(json.dumps({'code': code, 'shown': shown_versions, 'out': out.getvalue()}))
''')

    assert result['code'] == 1
    assert result['shown'] == ['aaa-cnr']
    assert "Available version of 'aaa-cnr'" in result['out']


def test_execute_install_script_propagates_script_failures():
    result = run(PACKS + '''
answers = [False, True, True, True]
calls = []
def fake_try(url, repo_path, cmd, instant_execution=False):
    calls.append(cmd)
    return answers.pop(0)
core.try_install_script = fake_try
core.cm_global.pip_overrides = {}
manager_util.get_installed_packages = lambda: {}
manager_util.PIPFixer = lambda *a, **k: type('Fixer', (), {'fix_broken': lambda self: None})()
core.manager_migration.has_system_user_api = lambda: False
pack = pathlib.Path(tmp) / 'pack'
pack.mkdir()
(pack / 'requirements.txt').write_text('demo-pkg\\n', encoding='utf-8')
(pack / 'install.py').write_text('', encoding='utf-8')
failed = core.execute_install_script('https://github.com/owner/pack', str(pack), instant_execution=True)
passed = core.execute_install_script('https://github.com/owner/pack', str(pack), instant_execution=True)
print(json.dumps({'failed': failed, 'passed': passed, 'calls': len(calls)}))
''')

    assert result == {'failed': False, 'passed': True, 'calls': 4}


def test_gitclone_install_fails_when_the_install_script_fails():
    result = run(PACKS + '''
from types import SimpleNamespace
core.get_default_custom_nodes_path = lambda: str(nodes)
core.get_custom_nodes_paths = lambda: [str(nodes)]
manager.reload = AsyncMock()
manager.get_custom_nodes = AsyncMock()
script_calls = []
def fake_execute(url, repo_path, instant_execution=False, no_deps=False):
    script_calls.append(repo_path)
    return len(script_calls) > 1
core.execute_install_script = fake_execute
def fake_clone(url, path, **kwargs):
    os.makedirs(path)
    return SimpleNamespace(git=SimpleNamespace(clear_cache=lambda: None), close=lambda: None)
core.git.Repo.clone_from = staticmethod(fake_clone)
failed = asyncio.run(core.gitclone_install('https://github.com/owner/git-pack', instant_execution=True))
passed = asyncio.run(core.gitclone_install('https://github.com/owner/git-pack-again', instant_execution=True))
print(json.dumps({'failed_result': failed.result, 'failed_msg': failed.msg, 'passed_result': passed.result, 'script_calls': len(script_calls)}))
''')

    assert result['failed_result'] is False
    assert result['passed_result'] is True
    assert result['script_calls'] == 2
    assert result['failed_msg'].startswith('Install script failed: https://github.com/owner/git-pack')
    assert 'clone remains in' in result['failed_msg']
    assert 'rerun will skip it as installed' in result['failed_msg']
    assert 'remove that folder before retrying' in result['failed_msg']


def test_execute_install_script_attempts_rest_after_a_command_raises():
    result = run(PACKS + '''
executed = []
fixed = []
def run_script(cmd, cwd='.'):
    executed.append(cmd)
    if len(executed) == 1:
        raise subprocess.CalledProcessError(1, cmd)
    return 0
core.manager_funcs.run_script = run_script
core.cm_global.pip_overrides = {}
core.cm_global.pip_blacklist = set()
core.cm_global.pip_downgrade_blacklist = []
manager_util.get_installed_packages = lambda: {}
manager_util.PIPFixer = lambda *a, **k: type('Fixer', (), {'fix_broken': lambda self: fixed.append(True)})()
core.manager_migration.has_system_user_api = lambda: False
pack = pathlib.Path(tmp) / 'pack'
pack.mkdir()
(pack / 'requirements.txt').write_text('demo-pkg\\nother-pkg\\n', encoding='utf-8')
(pack / 'install.py').write_text('', encoding='utf-8')
result = core.execute_install_script('https://github.com/owner/pack', str(pack), instant_execution=True)
print(json.dumps({'result': result, 'calls': executed, 'fixed': fixed}))
''')

    assert result['result'] is False
    assert len(result['calls']) == 3
    assert 'demo-pkg' in ' '.join(result['calls'][0])
    assert 'other-pkg' in ' '.join(result['calls'][1])
    assert result['calls'][2][-1] == 'install.py'
    assert result['fixed'] == [True]


def test_try_install_script_still_raises_for_the_other_callers():
    result = run(PACKS + '''
def run_script(cmd, cwd='.'):
    raise subprocess.CalledProcessError(7, cmd)
core.manager_funcs.run_script = run_script
core.cm_global.pip_blacklist = set()
core.cm_global.pip_downgrade_blacklist = []
raised = None
try:
    core.try_install_script('https://github.com/owner/pack', str(nodes), ['demo-pkg'], instant_execution=True)
except subprocess.CalledProcessError as e:
    raised = e.returncode
print(json.dumps({'raised': raised}))
''')

    assert result == {'raised': 7}


def test_comfyui_update_paths_fail_when_the_post_install_scripts_fail():
    result = run(PACKS + '''
from types import SimpleNamespace
comfy = pathlib.Path(tmp) / 'comfy'
(comfy / '.git').mkdir(parents=True)
branch = SimpleNamespace(name='main', tracking_branch=lambda: SimpleNamespace(remote_name='origin'))
repo = SimpleNamespace(
    head=SimpleNamespace(is_detached=False, commit=SimpleNamespace(hexsha='aaa')),
    active_branch=branch,
    remote=lambda **kwargs: SimpleNamespace(fetch=lambda: None),
    refs={'origin/main': SimpleNamespace(object=SimpleNamespace(hexsha='bbb'))},
)
core.git = SimpleNamespace(Repo=lambda path: repo)
pulled = []
core.git_pull = lambda path: pulled.append(path)
answers = [False, True, False, True]
core.execute_install_script = lambda *args, **kwargs: answers.pop(0)
path_failed = None
try:
    core.update_path(str(comfy))
except ValueError as e:
    path_failed = str(e)
path_passed = core.update_path(str(comfy))
tag_commit = object()
stable_repo = SimpleNamespace(
    remote=lambda name: SimpleNamespace(fetch=lambda: None),
    tags=[SimpleNamespace(name='v2', commit=tag_commit)],
    head=SimpleNamespace(commit=SimpleNamespace(hexsha='old')),
    git=SimpleNamespace(checkout=lambda name: None),
)
core.git = SimpleNamespace(Repo=lambda path: stable_repo)
core.get_remote_name = lambda repo: 'origin'
core.get_comfyui_versions = lambda repo: ([], 'v1', 'v2')
stable_failed = None
try:
    core.update_to_stable_comfyui(str(comfy))
except ValueError as e:
    stable_failed = str(e)
stable_passed = core.update_to_stable_comfyui(str(comfy))
print(json.dumps({'path_failed': path_failed, 'path_passed': path_passed,
                  'stable_failed': stable_failed, 'stable_passed': stable_passed,
                  'pulls': len(pulled)}))
''')

    assert result['path_failed'].startswith('Failed to execute ComfyUI post-install scripts')
    assert result['path_passed'] == 'updated'
    assert result['stable_failed'].startswith('Failed to execute ComfyUI post-install scripts')
    assert result['stable_passed'] == ['updated', 'v2']
    assert result['pulls'] == 2
