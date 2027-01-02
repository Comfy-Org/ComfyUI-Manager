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
