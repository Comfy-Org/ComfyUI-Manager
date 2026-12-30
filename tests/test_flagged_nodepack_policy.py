"""Behavioral checks against real v3 modules in an isolated ComfyUI runtime."""

import pytest

from test_install_flags_config import _run_child


PRELUDE = '''
import asyncio, io, logging, pathlib, zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import cnr_utils, manager_util
from comfy.cli_args import args
args.listen = '0.0.0.0'
core = manager_core
core.manager_funcs.is_flagged_install_allowed = lambda: False
config = core.get_config()
config['allow_flagged_nodepack_install'] = False
nodes = pathlib.Path(tmp) / 'custom_nodes'
nodes.mkdir()
core.get_default_custom_nodes_path = lambda: str(nodes)
manager = core.UnifiedManager()
core.unified_manager = manager
terminal = io.StringIO()
logging.getLogger().addHandler(logging.StreamHandler(terminal))
status = 'NodeVersionStatusFlagged'
http = 200
get = Mock(side_effect=lambda *a, **k: SimpleNamespace(status_code=http, json=lambda: {
    'id': 'version-id', 'node_id': 'fixture', 'version': '2.0.0', 'status': status,
    'downloadUrl': 'https://example.invalid/fixture.zip',
}))
cnr_utils.requests.get = get
def download(url, directory, name):
    with zipfile.ZipFile(pathlib.Path(directory) / name, 'w') as archive:
        archive.writestr('__init__.py', 'VERSION = "2.0.0"')
        archive.writestr('pyproject.toml', '[project]\\nname = "fixture"\\nversion = "2.0.0"\\n')
core.manager_downloader.download_url = Mock(side_effect=download)
core.manager_downloader.basic_download_url = core.manager_downloader.download_url
manager.execute_install_script = Mock(return_value=True)
'''


def run(body):
    stub = '''
comfy = types.ModuleType('comfy')
cli_args = types.ModuleType('comfy.cli_args')
cli_args.args = types.SimpleNamespace(listen='127.0.0.1')
sys.modules['comfy'] = comfy
sys.modules['comfy.cli_args'] = cli_args
'''
    return _run_child(stub + PRELUDE + body)


@pytest.mark.parametrize('permission,allowed', [(None, True), ('true', True), ('false', False)])
def test_cli_install_uses_only_parent_permission(permission, allowed):
    data = run(f'''
permission = {permission!r}
os.environ.pop('_COMFYUI_MANAGER_CNR_ALLOW_FLAGGED', None)
if permission is not None:
    os.environ['_COMFYUI_MANAGER_CNR_ALLOW_FLAGGED'] = permission
core.manager_funcs = core.ManagerFuncs()
args.listen = '127.0.0.1' if permission == 'false' else '0.0.0.0'
config['allow_flagged_nodepack_install'] = permission == 'false'
result = asyncio.run(manager.install_by_id('fixture', '2.0.0'))
print(json.dumps({{'ok': result.result, 'queries': get.call_count,
    'downloads': core.manager_downloader.download_url.call_count}}))
''')
    assert data == {'ok': allowed, 'queries': 1, 'downloads': int(allowed)}


@pytest.mark.parametrize('status,permission,allowed', [
    ('Active', False, True), ('Pending', False, True),
    ('Flagged', False, False), ('Flagged', True, True),
])
def test_install_policy_before_download(status, permission, allowed):
    data = run(f'''
status = {'NodeVersionStatus' + status!r}
core.manager_funcs.is_flagged_install_allowed = lambda: {permission!r}
result = asyncio.run(manager.install_by_id('fixture', '2.0.0'))
print(json.dumps({{'ok': result.result, 'message': result.msg,
    'terminal': terminal.getvalue(),
    'queries': get.call_count, 'downloads': core.manager_downloader.download_url.call_count,
    'installed': (nodes / 'fixture/__init__.py').exists()}}))
''')
    assert data['ok'] is allowed, data
    assert data['installed'] is allowed, data
    assert data['downloads'] == int(allowed), data
    assert data['queries'] == 1, data
    if not allowed:
        assert data['message'] == ('This action is not allowed by the current security configuration. '
                                   'See the terminal for details.')
        for detail in ('--listen 127.0.0.1', '--listen ::1', '0.0.0.0', '[default]',
                       'allow_flagged_nodepack_install = true', 'config.ini',
                       'trusted private network', 'Restart ComfyUI'):
            assert detail in data['terminal'], data
    else:
        assert 'allow_flagged_nodepack_install' not in data['terminal']


@pytest.mark.parametrize('http', [403, 404, 500])
def test_override_does_not_bypass_registry_refusal(http):
    data = run(f'''
http = {http}
core.manager_funcs.is_flagged_install_allowed = lambda: True
result = asyncio.run(manager.install_by_id('fixture', '2.0.0'))
print(json.dumps({{'ok': result.result, 'queries': get.call_count,
    'downloads': core.manager_downloader.download_url.call_count}}))
''')
    assert data == {'ok': False, 'queries': 1, 'downloads': 0}


@pytest.mark.parametrize('operation', ['install', 'lazy', 'instant'])
@pytest.mark.parametrize('return_postinstall', [False, True])
def test_direct_cnr_execution_and_postinstall(operation, return_postinstall):
    data = run(f'''
status = 'NodeVersionStatusActive'
operation = {operation!r}
return_postinstall = {return_postinstall!r}
installed = nodes / 'fixture'
if operation != 'install':
    installed.mkdir()
    (installed / '__init__.py').write_text('original')
    (installed / '.tracking').write_text('__init__.py')
    manager.active_nodes['fixture'] = ('1.0.0', str(installed))
manager.reserve_cnr_switch = Mock(return_value=True)
if operation == 'install':
    result = manager.cnr_install('fixture', instant_execution=True,
                                 no_deps=True, return_postinstall=return_postinstall)
else:
    result = manager.cnr_switch_version('fixture', instant_execution=operation == 'instant',
                                        no_deps=True, return_postinstall=return_postinstall)
assert result.result, result.msg
assert result.target == ('2.0.0' if operation == 'instant' else None)
effect = manager.reserve_cnr_switch if operation == 'lazy' else manager.execute_install_script
before = effect.call_count
if return_postinstall:
    assert result.postinstall()
if operation == 'lazy':
    assert effect.call_args.args[1] == 'https://example.invalid/fixture.zip'
    assert effect.call_args.args[-2:] == (True, 'NodeVersionStatusActive')
else:
    assert effect.call_args.kwargs == {{'instant_execution': True, 'no_deps': True}}
print(json.dumps({{'queries': get.call_count,
    'downloads': core.manager_downloader.download_url.call_count,
    'before': before, 'after': effect.call_count,
    'content': (installed / '__init__.py').read_text()}}))
''')
    assert data == {'queries': 1, 'downloads': int(operation != 'lazy'),
                    'before': int(not return_postinstall), 'after': 1,
                    'content': 'original' if operation == 'lazy' else 'VERSION = "2.0.0"'}


@pytest.mark.parametrize('operation', ['install', 'reinstall', 'lazy', 'instant', 'snapshot'])
def test_denial_preserves_installed_version(operation):
    data = run(f'''
installed = nodes / 'fixture'
installed.mkdir()
(installed / '__init__.py').write_text('VERSION = "1.0.0"')
(installed / '.tracking').write_text('__init__.py')
manager.active_nodes['fixture'] = ('1.0.0', str(installed))
manager.reserve_cnr_switch = Mock(return_value=True)
operation = {operation!r}
if operation == 'snapshot':
    manager.reload = AsyncMock()
    manager.get_custom_nodes = AsyncMock(return_value={{}})
    core.manager_util.restore_pip_snapshot = Mock()
    snapshot = pathlib.Path(tmp) / 'snapshot.json'
    snapshot.write_text(json.dumps({{'cnr_custom_nodes': {{'fixture': '2.0.0'}},
        'git_custom_nodes': {{}}, 'file_custom_nodes': []}}))
    asyncio.run(core.restore_snapshot(str(snapshot)))
elif operation in ('lazy', 'instant'):
    result = manager.cnr_switch_version('fixture', '2.0.0', instant_execution=operation == 'instant')
    assert not result.result, result.msg
elif operation == 'reinstall':
    result = asyncio.run(manager.reinstall_by_id('fixture', '2.0.0'))
    assert not result.result, result.msg
else:
    result = asyncio.run(manager.install_by_id('fixture', '2.0.0'))
    assert not result.result, result.msg
print(json.dumps({{'files': (installed / '__init__.py').read_text(),
    'queries': get.call_count, 'downloads': core.manager_downloader.download_url.call_count,
    'reservations': manager.reserve_cnr_switch.call_count}}))
''')
    assert data == {'files': 'VERSION = "1.0.0"', 'queries': 1, 'downloads': 0, 'reservations': 0}


@pytest.mark.parametrize('listen,allowed', [
    ('127.0.0.1', True), ('::1', True), ('127.0.0.1,::1', True),
    ('0.0.0.0', False), ('::', False), ('0.0.0.0,::', False),
    ('192.168.1.2', False), ('127.0.0.1,0.0.0.0', False), ('', False),
])
def test_all_listener_addresses_must_be_loopback(listen, allowed):
    data = run(f'''
print(json.dumps(manager_util.is_cnr_install_allowed('NodeVersionStatusFlagged', False, {listen!r})))
''')
    assert data is allowed


@pytest.mark.parametrize('addresses,allowed', [
    (['127.0.0.1', '::1'], True), (['127.0.0.1', '192.168.1.2'], False),
    ([], False), (None, False),
])
def test_hostname_must_resolve_exclusively_to_loopback(addresses, allowed):
    data = run(f'''
addresses = {addresses!r}
if addresses is None:
    manager_util.socket.getaddrinfo = Mock(side_effect=OSError('unresolvable'))
else:
    manager_util.socket.getaddrinfo = Mock(return_value=[
        (0, 0, 0, '', (ip, 0)) for ip in addresses])
print(json.dumps(manager_util.is_cnr_install_allowed('NodeVersionStatusFlagged', False, 'host.test')))
''')
    assert data is allowed


@pytest.mark.parametrize('state', ['nightly', 'disabled'])
def test_denial_preserves_enabled_state(state):
    data = run(f'''
state = {state!r}
installed = nodes / ('fixture' if state == 'nightly' else '.disabled/fixture@1_0_0')
installed.mkdir(parents=True)
(installed / '__init__.py').write_text('original')
if state == 'nightly':
    manager.active_nodes['fixture'] = ('nightly', str(installed))
else:
    manager.cnr_inactive_nodes['fixture'] = {{'1.0.0': str(installed)}}
before = repr((manager.active_nodes, manager.cnr_inactive_nodes))
result = asyncio.run(manager.install_by_id('fixture', '2.0.0'))
print(json.dumps({{'ok': result.result, 'original': (installed / '__init__.py').read_text(),
    'unchanged': before == repr((manager.active_nodes, manager.cnr_inactive_nodes)),
    'queries': get.call_count, 'downloads': core.manager_downloader.download_url.call_count}}))
''')
    assert data == {'ok': False, 'original': 'original', 'unchanged': True, 'queries': 1, 'downloads': 0}


def test_exact_installed_version_enables_without_registry_lookup():
    data = run('''
installed = nodes / '.disabled/fixture@2_0_0'
installed.mkdir(parents=True)
(installed / '__init__.py').write_text('already installed')
manager.cnr_inactive_nodes['fixture'] = {'2.0.0': str(installed)}
result = asyncio.run(manager.install_by_id('fixture', '2.0.0'))
assert manager.active_nodes['fixture'] == ('2.0.0', str(nodes / 'fixture'))
assert asyncio.run(manager.install_by_id('fixture', '2.0.0')).action == 'skip'
print(json.dumps({'ok': result.result, 'old_path': installed.exists(),
    'content': (nodes / 'fixture/__init__.py').read_text(), 'queries': get.call_count,
    'downloads': core.manager_downloader.download_url.call_count,
    'scripts': manager.execute_install_script.call_count}))
''')
    assert data == {'ok': True, 'old_path': False, 'content': 'already installed',
                    'queries': 0, 'downloads': 0, 'scripts': 0}


def test_unspecified_version_enable_restores_cnr_disabled_pack():
    data = run('''
installed = nodes / '.disabled/fixture@1_0_0'
installed.mkdir(parents=True)
(installed / '__init__.py').write_text('already installed')
manager.cnr_map['fixture'] = {'id': 'fixture'}
manager.cnr_inactive_nodes['fixture'] = {'1.0.0': str(installed)}
# version_spec=None: the inactive-dict fallback must recognize the disabled
# CNR pack (a dict never equals version_spec) and enable must restore it
# without re-downloading, instead of routing install_by_id to a fresh install
disabled = manager.is_disabled('fixture')
result = manager.unified_enable('fixture')
print(json.dumps({'disabled': disabled, 'ok': result.result, 'action': result.action,
    'msg': result.msg,
    'active_ok': manager.active_nodes.get('fixture') == ('1.0.0', str(nodes / 'fixture')),
    'old_path': installed.exists(),
    'downloads': core.manager_downloader.download_url.call_count}))
''')
    assert data == {'disabled': True, 'ok': True, 'action': 'enable', 'msg': None,
                    'active_ok': True, 'old_path': False, 'downloads': 0}


@pytest.mark.parametrize('key', ['1.0.0', '1.0.0-beta'])
def test_install_without_version_restores_the_disabled_version(key):
    data = run(f"""
status = 'NodeVersionStatusActive'
installed = nodes / '.disabled/fixture@1_0_0'
installed.mkdir(parents=True)
(installed / '__init__.py').write_text('v1')
(installed / '.tracking').write_text('__init__.py')
manager.cnr_map['fixture'] = {{'id': 'fixture', 'latest_version': {{'version': '2.0.0'}}}}
manager.cnr_inactive_nodes['fixture'] = {{{key!r}: str(installed)}}
result = asyncio.run(manager.install_by_id('fixture', instant_execution=True))
f = nodes / 'fixture/__init__.py'
print(json.dumps({{'ok': result.result, 'action': result.action, 'content': f.read_text() if f.exists() else None,
    'downloads': core.manager_downloader.download_url.call_count, 'queries': get.call_count}}))
""")
    assert data == {'ok': True, 'action': 'enable', 'content': 'v1', 'downloads': 0, 'queries': 0}


def press_enable(body):
    return f"BODY = {body!r}" + """
import ast
from aiohttp import web
source = pathlib.Path(core.__file__).with_name('manager_server.py').read_text(encoding='utf-8')
handler = [node for node in ast.parse(source).body
           if isinstance(node, ast.AsyncFunctionDef) and node.name == '_queue_node_install']
events = []
namespace = {'core': core, 'web': web, 'logging': logging, 'os': os,
    '_reject_non_json_content_type': lambda request: None, 'is_allowed_security_level': lambda level: True,
    'PromptServer': SimpleNamespace(instance=SimpleNamespace(send_sync=lambda event, data: events.append(data)))}
exec(compile(ast.Module(body=handler, type_ignores=[]), 'manager_server.py', 'exec'), namespace)
body = dict(BODY, channel='default', mode='cache', ui_id='row', skip_post_install=True)
response = asyncio.run(namespace['_queue_node_install'](SimpleNamespace(json=AsyncMock(return_value=body)), 'install'))
reported = [event['nodepack_result'] for event in events if event['status'] == 'done']
"""


def test_enable_button_answers_success_for_an_enabled_pack_that_the_registry_data_does_not_list():
    data = run("""
enabled, disabled = nodes / 'fixture', nodes / '.disabled/fixture@0_9_0'
for folder, version in ((enabled, '1.0.0'), (disabled, '0.9.0')):
    folder.mkdir(parents=True)
    (folder / '__init__.py').write_text(version)
manager.active_nodes['fixture'] = ('1.0.0', str(enabled))
manager.cnr_inactive_nodes['fixture'] = {'0.9.0': str(disabled)}
""" + press_enable({'id': 'fixture', 'version': '1.0.0', 'selected_version': '0.9.0'}) + """
print(json.dumps({'status': response.status, 'reported': reported,
    'enabled': (enabled / '__init__.py').read_text(), 'disabled': (disabled / '__init__.py').read_text()}))
""")
    assert data == {'status': 200, 'reported': [{'row': 'success'}], 'enabled': '1.0.0', 'disabled': '0.9.0'}


def test_enable_button_says_why_for_a_disabled_pack_that_the_registry_data_does_not_list():
    data = run("""
disabled = nodes / '.disabled/fixture@1_0_0'
disabled.mkdir(parents=True)
(disabled / '__init__.py').write_text('v1')
manager.cnr_inactive_nodes['fixture'] = {'1.0.0': str(disabled)}
""" + press_enable({'id': 'fixture', 'version': '1.0.0', 'selected_version': '1.0.0'}) + """
print(json.dumps({'status': response.status, 'text': response.text, 'reported': reported,
    'disabled': (disabled / '__init__.py').read_text(), 'enabled': (nodes / 'fixture').exists()}))
""")
    assert data == {'status': 400, 'text': 'Specified inactive node not exists: fixture', 'reported': [],
                    'disabled': 'v1', 'enabled': False}


@pytest.mark.parametrize('disabled, printed, enabled', [
    (['0.9.0', '1.0.0'], ['1/1 [ ENABLED ] fixture'], '0.9.0'),
    (['1.0.0'], ["ERROR: An error occurred while installing 'fixture'.",
                 'Specified inactive node path not exists: <folder>'], None),
], ids=['an older version is left', 'no version is left'])
def test_cli_install_without_version_when_the_newest_disabled_version_was_removed_after_the_scan(disabled, printed, enabled):
    data = run(f"DISABLED = {disabled!r}" + """
import ast, shutil, rich.console
status = 'NodeVersionStatusActive'
async def get_cnr_data(*args, **kwargs):
    return [{'id': 'fixture', 'name': 'Fixture', 'repository': 'https://github.com/owner/fixture',
             'publisher': {'name': 'owner'}, 'latest_version': {'version': '2.0.0'}}]
cnr_utils.get_cnr_data = get_cnr_data
sys.modules['folder_paths'].get_folder_paths = lambda name: [str(nodes)]
for version in DISABLED:
    folder = nodes / ('.disabled/fixture@' + version.replace('.', '_'))
    folder.mkdir(parents=True)
    (folder / '__init__.py').write_text(version)
    (folder / '.tracking').write_text('__init__.py\\npyproject.toml\\n')
    (folder / 'pyproject.toml').write_text(f'[project]\\nname = "fixture"\\nversion = "{version}"\\n')
asyncio.run(manager.reload('cache', dont_wait=False))
gone = nodes / '.disabled/fixture@1_0_0'
shutil.rmtree(gone)
source = (pathlib.Path(core.__file__).parent.parent / 'cm-cli.py').read_text(encoding='utf-8')
found = [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == 'install_node']
out = io.StringIO()
scope = {'core': core, 'unified_manager': manager, 'asyncio': asyncio, 'sys': sys,
    'print': rich.console.Console(file=out, width=1000, color_system=None).print,
    'cmd_ctx': SimpleNamespace(channel='default', mode='cache', no_deps=False)}
exec(compile(ast.Module(found, []), 'cm-cli.py', 'exec'), scope)
scope['install_node']('fixture', cnt_msg='1/1')
enabled = nodes / 'fixture/__init__.py'
print(json.dumps({'printed': [' '.join(line.replace(str(gone), '<folder>').split()) for line in out.getvalue().splitlines()],
    'enabled': enabled.read_text() if enabled.exists() else None,
    'downloads': core.manager_downloader.download_url.call_count}))
""")
    assert data == {'printed': printed, 'enabled': enabled, 'downloads': 0}


def test_reinstall_stops_when_the_installed_folder_cannot_be_moved_aside():
    data = run('''
status = 'NodeVersionStatusActive'
installed = nodes / 'fixture'
installed.mkdir()
manager.active_nodes['fixture'] = ('1.0.0', str(installed))
rename = os.rename
os.rename = Mock(side_effect=PermissionError('cannot move'))
result = asyncio.run(manager.reinstall_by_id('fixture', '2.0.0'))
os.rename = rename
print(json.dumps({'ok': result.result, 'moved': 'cannot move' in result.msg, 'kept': installed.is_dir(),
    'queries': get.call_count, 'downloads': core.manager_downloader.download_url.call_count}))
''')
    assert data == {'ok': False, 'moved': True, 'kept': True, 'queries': 1, 'downloads': 0}


@pytest.mark.parametrize('version', ['nightly', 'unknown'])
def test_git_reinstall_replaces_pack_and_reruns_script(version):
    data = run(f'''
version = {version!r}
installed = nodes / 'fixture'
installed.mkdir()
(installed / 'original.txt').write_text('original')
repo_url = 'https://example.invalid/fixture'
if version == 'nightly':
    manager.active_nodes['fixture'] = ('nightly', str(installed))
else:
    manager.unknown_active_nodes['fixture'] = (repo_url, str(installed))
manager.get_custom_nodes = AsyncMock(return_value={{
    'fixture': {{'repository': repo_url, 'files': [repo_url]}},
}})
get.side_effect = AssertionError('Git needs no CNR install query')
manager.processed_install.add(str(installed / 'install.py'))
manager.execute_install_script = core.UnifiedManager.execute_install_script.__get__(manager)
core.try_install_script = Mock(return_value=True)
def clone(url, path, **kwargs):
    assert url == repo_url
    path = pathlib.Path(path)
    assert not path.exists()
    path.mkdir()
    (path / 'replacement.txt').write_text('installed')
    (path / 'install.py').write_text('')
    assert manager.execute_install_script(url, str(path))
    return core.ManagedResult('install-git')
manager.repo_install = Mock(side_effect=clone)
result = asyncio.run(manager.reinstall_by_id('fixture', version))
print(json.dumps({{'ok': result.result, 'original': (installed / 'original.txt').exists(),
    'replacement': (installed / 'replacement.txt').read_text(),
    'clones': manager.repo_install.call_count, 'scripts': core.try_install_script.call_count}}))
''')
    assert data == {'ok': True, 'original': False, 'replacement': 'installed', 'clones': 1, 'scripts': 1}


def test_config_defaults_and_manual_edits_survive_settings_save():
    data = _run_child('''
write_ini('[default]\\nsecurity_level = normal\\n')
first = fresh_read()['allow_flagged_nodepack_install']
write_ini('[default]\\nsecurity_level = normal\\nallow_flagged_nodepack_install = true\\n')
manager_core.get_config()['db_mode'] = 'local'
manager_core.write_config()
cached = manager_core.get_config()['allow_flagged_nodepack_install']
fresh = fresh_read()['allow_flagged_nodepack_install']
print(json.dumps([first, cached, fresh]))
''')
    assert data == [False, False, True]


@pytest.mark.parametrize('raw,expected', [('TRUE', True), ('false', False), ('garbage', False)])
def test_config_value_roundtrip(raw, expected):
    data = _run_child(f'''
write_ini('[default]\\nallow_flagged_nodepack_install = {raw}\\n')
loaded = fresh_read()['allow_flagged_nodepack_install']
manager_core.get_config()['allow_flagged_nodepack_install'] = not loaded
manager_core.write_config()
print(json.dumps([loaded, fresh_read()['allow_flagged_nodepack_install']]))
''')
    assert data == [expected, not expected]


def test_flagged_latest_cannot_be_bypassed_via_nightly():
    data = run('''
manager.cnr_map['fixture'] = {
    'id': 'fixture', 'repository': 'https://github.com/example/flagged-pack',
    'latest_version': {'version': '2.0.0'},
}
manager.get_custom_nodes = AsyncMock(return_value={})
manager._install_git = Mock(return_value=core.ManagedResult('install-git'))
stable = asyncio.run(manager.install_by_id('fixture', '2.0.0'))
nightly = asyncio.run(manager.install_by_id('fixture', 'nightly'))
print(json.dumps({
    'stable_blocked': not stable.result,
    'nightly_blocked': not nightly.result,
    'git_install_calls': manager._install_git.call_count,
    'registry_checks': get.call_count,
}))
''')
    assert data == {
        'stable_blocked': True,
        'nightly_blocked': True,
        'git_install_calls': 0,
        'registry_checks': 2,
    }, data


def test_active_latest_can_still_be_installed_as_nightly():
    data = run('''
status = 'NodeVersionStatusActive'
manager.cnr_map['fixture'] = {
    'id': 'fixture', 'repository': 'https://github.com/example/fixture',
    'latest_version': {'version': '2.0.0'},
}
manager.get_custom_nodes = AsyncMock(return_value={})
manager._install_git = Mock(return_value=core.ManagedResult('install-git'))
result = asyncio.run(manager.install_by_id('fixture', 'nightly'))
print(json.dumps({'ok': result.result, 'git_install_calls': manager._install_git.call_count,
    'registry_checks': get.call_count}))
''')
    assert data == {'ok': True, 'git_install_calls': 1, 'registry_checks': 1}


def test_forked_channel_nightly_is_not_blocked_by_registry_flag():
    data = run('''
manager.cnr_map['fixture'] = {
    'id': 'fixture', 'repository': 'https://github.com/example/flagged-pack',
    'latest_version': {'version': '2.0.0'},
}
manager.get_custom_nodes = AsyncMock(return_value={
    'fixture': {'repository': 'https://github.com/example/fork', 'files': ['https://github.com/example/fork']},
})
manager._install_git = Mock(return_value=core.ManagedResult('install-git'))
result = asyncio.run(manager.install_by_id('fixture', 'nightly', channel='forked'))
print(json.dumps({'ok': result.result, 'git_install_calls': manager._install_git.call_count,
    'git_url': manager._install_git.call_args.args[2], 'registry_checks': get.call_count}))
''')
    assert data == {'ok': True, 'git_install_calls': 1,
                    'git_url': 'https://github.com/example/fork', 'registry_checks': 0}


def test_disabled_nightly_copy_reactivates_without_registry_lookup():
    data = run('''
installed = nodes / '.disabled/fixture@nightly'
installed.mkdir(parents=True)
(installed / '__init__.py').write_text('already installed')
manager.cnr_map['fixture'] = {
    'id': 'fixture', 'repository': 'https://github.com/example/flagged-pack',
    'latest_version': {'version': '2.0.0'},
}
manager.nightly_inactive_nodes['fixture'] = str(installed)
manager.get_custom_nodes = AsyncMock(return_value={})
manager._install_git = Mock(return_value=core.ManagedResult('install-git'))
result = asyncio.run(manager.install_by_id('fixture', 'nightly'))
print(json.dumps({'ok': result.result, 'action': result.action,
    'old_path': installed.exists(), 'content': (nodes / 'fixture/__init__.py').read_text(),
    'git_install_calls': manager._install_git.call_count,
    'registry_checks': get.call_count}))
''')
    assert data == {'ok': True, 'action': 'enable', 'old_path': False,
                    'content': 'already installed', 'git_install_calls': 0,
                    'registry_checks': 0}, data


def test_flagged_nightly_alias_url_is_still_blocked():
    data = run('''
manager.cnr_map['fixture'] = {
    'id': 'fixture', 'repository': 'https://github.com/example/flagged-pack',
    'latest_version': {'version': '2.0.0'},
}
manager._install_git = Mock(return_value=core.ManagedResult('install-git'))
result = asyncio.run(manager.install_by_id(
    'fixture', 'nightly', repo_url='https://github.com/example/flagged-pack.git'))
print(json.dumps({'ok': result.result, 'git_install_calls': manager._install_git.call_count,
    'registry_checks': get.call_count}))
''')
    assert data == {'ok': False, 'git_install_calls': 0, 'registry_checks': 1}, data


def test_nightly_guard_rejects_failed_registry_lookup_for_released_version():
    data = run('''
http = 503
manager.cnr_map['fixture'] = {
    'id': 'fixture', 'repository': 'https://github.com/example/flagged-pack',
    'latest_version': {'version': '2.0.0'},
}
manager.get_custom_nodes = AsyncMock(return_value={})
manager._install_git = Mock(return_value=core.ManagedResult('install-git'))
result = asyncio.run(manager.install_by_id('fixture', 'nightly'))
print(json.dumps({'ok': result.result, 'msg': result.msg,
    'git_install_calls': manager._install_git.call_count,
    'registry_checks': get.call_count}))
''')
    assert data == {'ok': False, 'msg': 'not available node: fixture@2.0.0',
                    'git_install_calls': 0, 'registry_checks': 1}, data


def test_nightly_without_cnr_release_still_installs_after_failed_lookup():
    data = run('''
http = 503
manager.cnr_map['fixture'] = {
    'id': 'fixture', 'repository': 'https://github.com/example/flagged-pack',
    'latest_version': {'version': 'nightly'},
}
manager.get_custom_nodes = AsyncMock(return_value={})
manager._install_git = Mock(return_value=core.ManagedResult('install-git'))
result = asyncio.run(manager.install_by_id('fixture', 'nightly'))
print(json.dumps({'ok': result.result, 'git_install_calls': manager._install_git.call_count,
    'registry_checks': get.call_count}))
''')
    assert data == {'ok': True, 'git_install_calls': 1, 'registry_checks': 1}, data


def test_flagged_nightly_reinstall_is_blocked_before_folders_move():
    data = run('''
installed = nodes / 'fixture'
installed.mkdir()
(installed / 'original.txt').write_text('original')
manager.cnr_map['fixture'] = {
    'id': 'fixture', 'repository': 'https://github.com/example/flagged-pack',
    'latest_version': {'version': '2.0.0'},
}
manager.active_nodes['fixture'] = ('nightly', str(installed))
manager.get_custom_nodes = AsyncMock(return_value={})
manager._install_git = Mock(return_value=core.ManagedResult('install-git'))
result = asyncio.run(manager.reinstall_by_id('fixture', 'nightly'))
print(json.dumps({'ok': result.result,
    'original': (installed / 'original.txt').exists(),
    'installed': installed.is_dir(),
    'git_install_calls': manager._install_git.call_count,
    'registry_checks': get.call_count}))
''')
    assert data == {'ok': False, 'original': True, 'installed': True,
                    'git_install_calls': 0, 'registry_checks': 1}, data


def test_flagged_nightly_dependency_preview_raises_before_clone():
    data = run('''
manager.cnr_map['fixture'] = {
    'id': 'fixture', 'repository': 'https://github.com/example/flagged-pack',
    'latest_version': {'version': '2.0.0'},
}
manager.get_custom_nodes = AsyncMock(return_value={})
core.git.Repo.clone_from = Mock()
outcome = 'no-raise'
try:
    asyncio.run(manager.dependency_changes('fixture', 'nightly'))
except core.manager_util.FlaggedInstallNotAllowed:
    outcome = 'flagged'
print(json.dumps({'outcome': outcome,
    'clone_calls': core.git.Repo.clone_from.call_count,
    'registry_checks': get.call_count}))
''')
    assert data == {'outcome': 'flagged', 'clone_calls': 0, 'registry_checks': 1}, data


def test_synthetic_nightly_survives_registry_connection_failure():
    data = run('''
get.side_effect = ConnectionError('registry unreachable')
manager.cnr_map['fixture'] = {
    'id': 'fixture', 'repository': 'https://github.com/example/flagged-pack',
    'latest_version': {'version': 'nightly'},
}
manager.get_custom_nodes = AsyncMock(return_value={})
manager._install_git = Mock(return_value=core.ManagedResult('install-git'))
result = asyncio.run(manager.install_by_id('fixture', 'nightly'))
print(json.dumps({'ok': result.result, 'git_install_calls': manager._install_git.call_count,
    'registry_checks': get.call_count}))
''')
    assert data == {'ok': True, 'git_install_calls': 1, 'registry_checks': 1}, data


def test_released_nightly_fails_closed_on_registry_connection_failure():
    data = run('''
get.side_effect = ConnectionError('registry unreachable')
manager.cnr_map['fixture'] = {
    'id': 'fixture', 'repository': 'https://github.com/example/flagged-pack',
    'latest_version': {'version': '2.0.0'},
}
manager.get_custom_nodes = AsyncMock(return_value={})
manager._install_git = Mock(return_value=core.ManagedResult('install-git'))
result = asyncio.run(manager.install_by_id('fixture', 'nightly'))
print(json.dumps({'ok': result.result, 'msg': result.msg,
    'git_install_calls': manager._install_git.call_count,
    'registry_checks': get.call_count}))
''')
    assert data == {'ok': False, 'msg': 'not available node: fixture@2.0.0',
                    'git_install_calls': 0, 'registry_checks': 1}, data
