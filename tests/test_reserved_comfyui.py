import os
import subprocess
import sys
from pathlib import Path

import pytest

from test_install_flags_config import GIT_LOCATION
from test_reserved_actions_apply import APPLY
from test_reserved_actions_server import RESERVED
from test_check_update_server import ON_DISK, run

COMFYUI = '''
fetched = []
for name in ('fetch', 'pull'):
    setattr(core.git.Remote, name, (lambda original, name: lambda self, *args, **kwargs: fetched.append(name) or original(self, *args, **kwargs))(
        getattr(core.git.Remote, name), name))

def git(path, *args):
    return subprocess.run(['git', *args], cwd=path, check=True, capture_output=True, text=True).stdout.strip()

def a_comfyui(at='v0.3.59', first_requirement=None):
    upstream = pathlib.Path(tmp) / 'comfyui-upstream'
    upstream.mkdir()
    git(upstream, 'init', '-q', '-b', 'master')
    for minor, tag in ((59, 'v0.3.59'), (60, 'v0.3.60'), (61, None)):
        first = f'{first_requirement}==1.{minor}\\n' if first_requirement else ''
        (upstream / 'requirements.txt').write_text(f'{first}comfyui-frontend-package==1.{minor}\\n')
        git(upstream, 'add', '.')
        git(upstream, 'commit', '-q', '-m', f'1.{minor}')
        if tag:
            git(upstream, 'tag', tag)
    git(tmp, 'clone', '-q', '--bare', str(upstream), 'comfyui-remote.git')
    comfy = pathlib.Path(tmp) / 'ComfyUI'
    git(tmp, 'clone', '-q', 'comfyui-remote.git', str(comfy))
    if at == 'behind':
        git(comfy, 'reset', '-q', '--hard', 'HEAD~1')
    elif at != 'master':
        git(comfy, 'checkout', '-q', at)
    core.comfy_path = str(comfy)
    return comfy

def state(comfy):
    return [git(comfy, 'rev-parse', 'HEAD'), git(comfy, 'rev-parse', '--abbrev-ref', 'HEAD'), git(comfy, 'status', '--porcelain')]

def unreachable(comfy):
    git(comfy, 'remote', 'set-url', 'origin', str(pathlib.Path(tmp) / 'unreachable.git'))

def install_scripts():
    return (pathlib.Path(core.manager_startup_script_path) / 'install-scripts.txt').exists()

def update_comfyui_route(policy):
    queued = []
    config['update_policy'] = policy
    return route('update_comfyui', task_queue=SimpleNamespace(put=queued.append)), queued

def switch_route(version, allowed=True):
    return route('comfyui_switch_version', {'ver': version}, allowed=allowed, SECURITY_MESSAGE_NORMAL_MINUS='')

def view():
    return route('get_reserved_actions')[1]['reserved']

def scheduled_switch(version):
    return ('/comfyui', 'switch-comfyui', core.check_switch_comfyui(version).params)

def the_real_get_config():
    tree = ast.parse(pathlib.Path(core.__file__).read_text(encoding='utf-8'))
    found = [x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name == 'get_config']
    exec(compile(ast.Module(found, []), core.__file__, 'exec'), core.__dict__)
    core.cached_config = None

def config_ini(text=None):
    import configparser
    if text is not None:
        pathlib.Path(core.manager_config_path).write_text(text)
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.read(core.manager_config_path)
    return dict(parser['default'])
'''


def reserve(body):
    return run(ON_DISK + RESERVED + COMFYUI + body)


def apply(body):
    return run(ON_DISK + APPLY + COMFYUI + body)


CM_CLI = Path(__file__).resolve().parent.parent / 'cm-cli.py'
UPDATE = {'kind': 'update-comfyui', 'version': None}


def switch(version):
    return {'kind': 'switch-comfyui', 'version': version}


@pytest.mark.parametrize('policy, stable', [('stable-comfyui', True), ('nightly-comfyui', False)])
def test_an_update_of_comfyui_is_reserved_without_a_fetch_and_changes_nothing(policy, stable):
    data = reserve(f'''
comfy = a_comfyui()
unreachable(comfy)
before = state(comfy)
answer, queued = update_comfyui_route({policy!r})
emit({{'answer': answer, **a_queue(*queued), 'view': view(), 'comfyui unchanged': state(comfy) == before, 'fetched': fetched,
       'install scripts': install_scripts(), 'update policy': config['update_policy']}})
''')
    assert data == {'answer': [200, None], 'answers': {'comfyui': 'success'}, 'restart': True,
                    'reserved': {'version': 1, 'actions': [{'key': '/comfyui', 'kind': 'update-comfyui', 'params': {'stable': stable}}]},
                    'unchanged': True, 'view': {'/comfyui': UPDATE}, 'comfyui unchanged': True, 'fetched': [],
                    'install scripts': False, 'update policy': policy}


@pytest.mark.parametrize('setup, policy, refusal', [
    ("core.comfy_path = str(nodes.parent)", 'stable-comfyui', "ComfyUI is not a git repository: {tmp}"),
    ("git(a_comfyui(), 'remote', 'remove', 'origin')", 'stable-comfyui', "ComfyUI has no remote to update from"),
    ("git(a_comfyui(), 'remote', 'remove', 'origin')", 'nightly-comfyui', "ComfyUI has no remote to update from"),
], ids=['not a git repository', 'a release without a remote', 'nightly without a remote'])
def test_an_update_of_comfyui_that_cannot_be_carried_out_is_refused_and_reserves_nothing(setup, policy, refusal):
    data = reserve(f'''
{setup}
answer, queued = update_comfyui_route({policy!r})
emit({{**a_queue(*queued), 'tmp': str(nodes.parent)}})
''')
    assert data == {'answers': {'comfyui': refusal.format(tmp=data['tmp'])}, 'restart': False, 'reserved': None, 'unchanged': True,
                    'tmp': data['tmp']}


def test_a_switch_of_comfyui_is_reserved_and_checks_out_nothing():
    data = reserve('''
comfy = a_comfyui()
before = state(comfy)
emit({'release': switch_route('v0.3.60'), 'after the release': view(), 'nightly': switch_route('nightly'), 'after nightly': view(),
      'levels': levels, 'comfyui unchanged': state(comfy) == before, 'fetched': fetched, 'update policy': config.get('update_policy')})
''')
    assert data == {'release': [200, None], 'after the release': {'/comfyui': switch('v0.3.60')},
                    'nightly': [200, None], 'after nightly': {'/comfyui': switch('nightly')}, 'levels': [],
                    'comfyui unchanged': True, 'fetched': [], 'update policy': None}


@pytest.mark.parametrize('version', ['v9.9.9', '-v0.3.60', 'refs/tags/v0.3.60'])
def test_a_switch_to_a_version_that_is_not_a_tag_is_refused_and_keeps_the_reservation(version):
    data = reserve(f'''
comfy = a_comfyui()
switch_route('v0.3.60')
before = state(comfy)
emit({{'answer': switch_route({version!r}), 'view': view(), 'comfyui unchanged': state(comfy) == before}})
''')
    assert data == {'answer': [400, None], 'view': {'/comfyui': switch('v0.3.60')}, 'comfyui unchanged': True}


def test_a_switch_to_the_version_that_comfyui_is_at_cancels_the_reserved_one():
    data = reserve('''
a_comfyui()
config['update_policy'] = 'stable-comfyui'
reserved = [switch_route('v0.3.60'), view()]
emit({'reserved': reserved, 'answer': switch_route('v0.3.59'), 'view': view(), 'file': reserved_file()})
''')
    assert data == {'reserved': [[200, None], {'/comfyui': switch('v0.3.60')}], 'answer': [200, None], 'view': {}, 'file': None}


@pytest.mark.parametrize('policy, reserved', [
    ('stable-comfyui', {}),
    ('nightly-comfyui', {'/comfyui': switch('v0.3.59')}),
], ids=['under the stable policy', 'under the nightly policy'])
def test_a_switch_to_the_release_that_comfyui_is_at_is_reserved_while_the_update_policy_is_not_the_one_of_a_release(policy, reserved):
    data = reserve(f'''
a_comfyui()
config['update_policy'] = {policy!r}
emit({{'answer': switch_route('v0.3.59'), 'view': view()}})
''')
    assert data == {'answer': [200, None], 'view': reserved}


def test_a_switch_to_an_older_release_below_the_security_level_is_refused_and_reserves_nothing():
    data = reserve('''
a_comfyui('v0.3.60')
emit({'answer': switch_route('v0.3.59', allowed=False), 'levels': levels, 'view': view()})
''')
    assert data == {'answer': [403, {'error': 'security_level'}], 'levels': ['high'], 'view': {}}


def test_the_later_of_an_update_and_a_switch_of_comfyui_is_reserved_and_canceled_by_its_key():
    data = reserve('''
a_comfyui()
switch_route('v0.3.60')
a_queue(*update_comfyui_route('stable-comfyui')[1])
after_the_update = view()
switch_route('v0.3.60')
emit({'after the update': after_the_update, 'after the switch': view(), 'cancel': route('cancel_reserved_action', {'id': '/comfyui'}),
      'again': route('cancel_reserved_action', {'id': '/comfyui'}), 'file': reserved_file()})
''')
    assert data == {'after the update': {'/comfyui': UPDATE}, 'after the switch': {'/comfyui': switch('v0.3.60')},
                    'cancel': [200, {'reserved': {}}], 'again': [404, "No action is scheduled for '/comfyui'"], 'file': None}


GIT_URL_ROUTE = ("config['allow_git_url_install'] = True\n"
                 "listener = SimpleNamespace(is_dedicated_install_allowed=lambda flag, listen: bool(flag) and listen == '127.0.0.1', "
                 "args=SimpleNamespace(listen={listen!r}), SECURITY_MESSAGE_FLAG_GIT_URL='')\n"
                 "route('install_custom_node_git_url', {{'url': 'https://github.com/example/ComfyUI-New'}}, allowed=False, **vars(listener))\n")


@pytest.mark.parametrize('schedule, key, cancel', [
    ("a_comfyui()\na_queue(*update_comfyui_route('stable-comfyui')[1])", '/comfyui', [200, {'reserved': {}}]),
    ("a_comfyui()\nswitch_route('v0.3.60', allowed=False)", '/comfyui', [200, {'reserved': {}}]),
    ("a_comfyui('v0.3.60')\nswitch_route('v0.3.59')", '/comfyui', [403, {'error': 'security_level'}]),
    ("pack('comfyui-foo', 'comfyui-foo', tracking=True)\nreload()\nqueued = []\n"
     "route('disable_node', {'id': 'comfyui-foo', 'version': '1.0.1', 'ui_id': 'row'}, task_queue=SimpleNamespace(put=queued.append))\n"
     "a_queue(*queued)", 'comfyui-foo', [200, {'reserved': {}}]),
    (GIT_URL_ROUTE.format(listen='127.0.0.1'), 'ComfyUI-New', [200, {'reserved': {}}]),
    (GIT_URL_ROUTE.format(listen='127.0.0.1') + "listener.args.listen = '0.0.0.0'", 'ComfyUI-New', [403, {'error': 'security_level'}]),
    ("pack('comfyui-foo', 'comfyui-foo', tracking=True)\nreload()\na_queue(('uninstall', ('foo', 'comfyui-foo', False)))", 'comfyui-foo',
     [403, {'error': 'security_level'}]),
], ids=['an update of comfyui', 'a switch of comfyui to a newer version', 'a switch of comfyui to an older version', 'a disable',
        'an install by git url on a loopback listener', 'an install by git url on another listener', 'an uninstall'])
def test_a_scheduled_action_can_be_canceled_wherever_it_could_be_scheduled(schedule, key, cancel):
    data = reserve(f'''
listener = SimpleNamespace()
{schedule}
scheduled = view()
emit({{'scheduled': list(scheduled), 'cancel': route('cancel_reserved_action', {{'id': {key!r}}}, allowed=False, **vars(listener)),
       'left': list(view())}})
''')
    assert data == {'scheduled': [key], 'cancel': cancel, 'left': [] if cancel[0] == 200 else [key]}


@pytest.mark.parametrize('folder', ['comfyui', 'ComfyUI'])
def test_a_nodepack_named_like_comfyui_has_its_own_reservation(folder):
    data = reserve(f'''
pack({folder!r}, git_url=listed({folder!r}))
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
a_comfyui()
a_queue(*update_comfyui_route('stable-comfyui')[1])
update_all = run_update_all()
a_queue(('uninstall', ('row', {folder!r}, True)), ('disable', ('foo', 'comfyui-foo', False)))
every = view()
rows = {{key: row.get('reserved') for key, row in node_list({{'mode': 'cache'}}).items() if row.get('reserved')}}
route('cancel_reserved_action', {{'id': '/comfyui'}})
without_comfyui = view()
route('cancel_reserved_action', {{'id': {folder!r}}})
emit({{'update all': update_all, 'every': every, 'rows': rows, 'without comfyui': without_comfyui, 'left': view()}})
''')
    disable = {'kind': 'disable', 'version': None}
    uninstall = {'kind': 'uninstall', 'version': None}
    assert data == {'update all': sorted([folder, 'comfyui-foo']),
                    'every': {'/comfyui': UPDATE, folder: uninstall, 'comfyui-foo': disable},
                    'rows': {folder: uninstall, 'comfyui-foo': disable},
                    'without comfyui': {folder: uninstall, 'comfyui-foo': disable}, 'left': {'comfyui-foo': disable}}


DISABLE_FOO = "('comfyui-foo', 'disable', {'id': 'comfyui-foo', 'is_unknown': False})"
UNREACHABLE = "fatal: '<tmp>/unreachable.git' does not appear to be a git repository"


def test_the_start_updates_comfyui_to_the_newest_release_after_every_nodepack_and_installs_its_requirements_at_once():
    data = apply(f'''
comfy = a_comfyui()
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
ran = scripts_run_at_once()
emit({{**apply(('/comfyui', 'update-comfyui', {{'stable': True}}), {DISABLE_FOO}), 'at': git(comfy, 'describe', '--tags'),
       'ran': ran, 'install scripts': reserved_scripts()}})
''')
    assert data == {'lines': ['1/2 [ DISABLED ] comfyui-foo', '2/2 [ UPDATED ] /comfyui'], 'code': 0,
                    'results': {'comfyui-foo': {'kind': 'disable', 'status': 'success', 'msg': ''},
                                '/comfyui': {'kind': 'update-comfyui', 'status': 'success', 'msg': 'v0.3.60'}},
                    'at': 'v0.3.60', 'ran': ['comfyui-frontend-package==1.60'], 'install scripts': []}


@pytest.mark.parametrize('at, installed, results, ran', [
    ('behind', {}, {'kind': 'update-comfyui', 'status': 'success', 'msg': 'nightly'}, ['comfyui-frontend-package==1.61']),
    ('master', {'comfyui_frontend_package': '1.61'}, {'kind': 'update-comfyui', 'status': 'skip', 'msg': 'ComfyUI is already up to date.'}, []),
], ids=['behind the remote', 'up to date'])
def test_the_start_updates_comfyui_to_the_head_of_its_remote(at, installed, results, ran):
    data = apply(f'''
comfy = a_comfyui({at!r})
ran = scripts_run_at_once()
core.manager_util.get_installed_packages = lambda renew=False: {installed!r}
result = apply(('/comfyui', 'update-comfyui', {{'stable': False}}))
emit({{'results': result['results'], 'code': result['code'], 'the remote': git(comfy, 'rev-parse', 'HEAD') == git(pathlib.Path(tmp) / 'comfyui-remote.git', 'rev-parse', 'master'),
       'ran': ran, 'install scripts': reserved_scripts()}})
''')
    assert data == {'results': {'/comfyui': results}, 'code': 0, 'the remote': True, 'ran': ran, 'install scripts': []}


def test_an_update_of_comfyui_that_fails_at_the_start_is_an_error_and_the_other_actions_are_carried_out():
    data = apply(f'''
comfy = a_comfyui('behind')
unreachable(comfy)
before = state(comfy)
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
emit(json.loads(json.dumps({{**apply(('/comfyui', 'update-comfyui', {{'stable': False}}), {DISABLE_FOO}), 'comfyui unchanged': state(comfy) == before}}).replace(tmp, '<tmp>')))
''')
    assert data['code'] == 1
    assert data['results'] == {'comfyui-foo': {'kind': 'disable', 'status': 'success', 'msg': ''},
                               '/comfyui': {'kind': 'update-comfyui', 'status': 'error', 'msg': UNREACHABLE}}
    assert data['comfyui unchanged'] is True


@pytest.mark.parametrize('stable', [True, False], ids=['a release', 'nightly'])
def test_an_update_of_comfyui_at_a_release_that_cannot_fetch_leaves_comfyui_as_it_was(stable):
    data = apply(f'''
comfy = a_comfyui()
unreachable(comfy)
before = state(comfy)
ran = scripts_run_at_once()
result = apply(('/comfyui', 'update-comfyui', {{'stable': {stable!r}}}))
emit(json.loads(json.dumps({{'results': result['results'], 'comfyui unchanged': state(comfy) == before, 'ran': ran}}).replace(tmp, '<tmp>')))
''')
    assert data == {'results': {'/comfyui': {'kind': 'update-comfyui', 'status': 'error', 'msg': UNREACHABLE}},
                    'comfyui unchanged': True, 'ran': []}


def test_an_update_of_comfyui_to_a_release_that_finds_no_release_at_the_start_has_that_as_its_reason():
    data = apply('''
comfy = a_comfyui('master')
for repository in (comfy, pathlib.Path(tmp) / 'comfyui-remote.git'):
    git(repository, 'tag', '-d', 'v0.3.59', 'v0.3.60')
before = state(comfy)
result = apply(('/comfyui', 'update-comfyui', {'stable': True}))
emit({'results': result['results'], 'comfyui unchanged': state(comfy) == before})
''')
    assert data == {'results': {'/comfyui': {'kind': 'update-comfyui', 'status': 'error', 'msg': 'No version tag of ComfyUI was found'}},
                    'comfyui unchanged': True}


def test_a_nightly_update_of_comfyui_at_a_release_installs_the_requirements_of_the_default_branch():
    data = apply('''
comfy = a_comfyui()
ran = scripts_run_at_once()
result = apply(('/comfyui', 'update-comfyui', {'stable': False}))
emit({'results': result['results'], 'branch': state(comfy)[1], 'ran': ran})
''')
    assert data == {'results': {'/comfyui': {'kind': 'update-comfyui', 'status': 'success', 'msg': 'nightly'}},
                    'branch': 'master', 'ran': ['comfyui-frontend-package==1.61']}


CONFIG = "[default]\npreview_method = taesd\nsecurity_level = normal\nupdate_policy = {}\n"


@pytest.mark.parametrize('version, before, after, at, ran', [
    ('v0.3.59', 'nightly-comfyui', 'stable-comfyui', 'v0.3.59', ['comfyui-frontend-package==1.59']),
    ('nightly', 'stable-comfyui', 'nightly-comfyui', 'v0.3.60-1-', ['comfyui-frontend-package==1.61']),
    ('v0.3.60', 'nightly-comfyui', 'stable-comfyui', 'v0.3.60', []),
], ids=['a release', 'nightly', 'the release it is at'])
def test_the_start_switches_comfyui_installs_the_requirements_that_are_not_met_and_then_sets_only_the_update_policy(version, before, after, at, ran):
    data = apply(f'''
comfy = a_comfyui('v0.3.60')
ran = scripts_run_at_once()
core.manager_util.get_installed_packages = lambda renew=False: {{'comfyui_frontend_package': '1.60'}}
the_real_get_config()
config_ini({CONFIG.format(before)!r})
emit({{**apply(scheduled_switch({version!r})), 'at': git(comfy, 'describe', '--tags'), 'ran': ran,
       'config': config_ini()}})
''')
    assert data.pop('at').startswith(at)
    assert data == {'lines': ['1/1 [ SWITCHED ] /comfyui'], 'code': 0,
                    'results': {'/comfyui': {'kind': 'switch-comfyui', 'status': 'success', 'msg': version}},
                    'ran': ran, 'config': {'preview_method': 'taesd', 'security_level': 'normal', 'update_policy': after}}


def test_a_switch_to_nightly_that_cannot_fetch_leaves_comfyui_and_the_update_policy_as_they_were():
    data = apply(f'''
comfy = a_comfyui()
unreachable(comfy)
before = state(comfy)
ran = scripts_run_at_once()
the_real_get_config()
config_ini({CONFIG.format('stable-comfyui')!r})
result = apply(('/comfyui', 'switch-comfyui', {{'version': 'nightly'}}))
emit({{'result': json.loads(json.dumps(result['results']['/comfyui']).replace(tmp, '<tmp>')), 'code': result['code'],
       'comfyui unchanged': state(comfy) == before, 'ran': ran, 'config': config_ini()}})
''')
    assert data == {'result': {'kind': 'switch-comfyui', 'status': 'error', 'msg': UNREACHABLE}, 'code': 1, 'comfyui unchanged': True, 'ran': [],
                    'config': {'preview_method': 'taesd', 'security_level': 'normal', 'update_policy': 'stable-comfyui'}}


def test_cm_cli_update_comfyui_that_cannot_fetch_says_so_and_leaves_comfyui_as_it_was():
    data = apply('''
comfy = a_comfyui()
unreachable(comfy)
before = state(comfy)
update_comfyui, lines = cm_cli_command('update_comfyui', comfy_path=str(comfy))
update_comfyui()
emit(json.loads(json.dumps({'lines': lines(), 'comfyui unchanged': state(comfy) == before}).replace(tmp, '<tmp>')))
''')
    assert data == {'lines': ['Updating ComfyUI has failed: ' + UNREACHABLE], 'comfyui unchanged': True}


def test_cm_cli_update_comfyui_updates_and_installs_the_requirements_at_once():
    data = apply('''
comfy = a_comfyui('behind')
ran = scripts_run_at_once()
update_comfyui, lines = cm_cli_command('update_comfyui', comfy_path=str(comfy))
update_comfyui()
emit({'lines': lines(), 'the remote': git(comfy, 'rev-parse', 'HEAD') == git(pathlib.Path(tmp) / 'comfyui-remote.git', 'rev-parse', 'master'),
      'ran': ran, 'install scripts': reserved_scripts()})
''')
    assert data == {'lines': ['ComfyUI is updated.'], 'the remote': True, 'ran': ['comfyui-frontend-package==1.61'], 'install scripts': []}


ONLY_THE_UPDATE = '''
def apply_only_the_update(*actions):
    command, lines = cm_cli_command('apply_reserved')
    path = reserved_file(*actions)
    command(str(path), None, None, True)
    return {'lines': lines(), 'left': [x['key'] for x in json.loads(path.read_text())['actions']] if path.exists() else None}
'''


@pytest.mark.parametrize('comfyui_action, lines, left, updated', [
    ("('/comfyui', 'update-comfyui', {'stable': False})", ['1/1 [ UPDATED ] /comfyui'], ['comfyui-foo'], True),
    ("('/comfyui', 'update-comfyui', {'stable': 'nightly'})", [], ['/comfyui', 'comfyui-foo'], False),
    ("('/comfyui', 'switch-comfyui', {'version': 'v0.3.60'})", [], ['/comfyui', 'comfyui-foo'], False),
], ids=['an update', 'an update with params the server does not write', 'a switch'])
def test_on_an_older_comfyui_the_start_carries_out_only_the_update_of_comfyui(comfyui_action, lines, left, updated):
    data = apply(ONLY_THE_UPDATE + f'''
comfy = a_comfyui('behind')
pack('comfyui-foo', 'comfyui-foo', tracking=True)
reload()
before = state(comfy)
scripts_run_at_once()
emit({{**apply_only_the_update({comfyui_action}, {DISABLE_FOO}), 'updated': state(comfy) != before, 'foo': (nodes / 'comfyui-foo').exists()}})
''')
    assert data == {'lines': lines, 'left': left, 'updated': updated, 'foo': True}


def test_on_an_older_comfyui_a_file_with_only_the_update_of_comfyui_is_removed_once_the_update_is_reported():
    data = apply(ONLY_THE_UPDATE + '''
a_comfyui()
scripts_run_at_once()
emit(apply_only_the_update(('/comfyui', 'update-comfyui', {'stable': True})))
''')
    assert data == {'lines': ['1/1 [ UPDATED ] /comfyui'], 'left': None}


@pytest.mark.parametrize('actions, scheduled, left', [
    ("('/comfyui', 'update-comfyui', {'stable': True})", ['update-comfyui'], None),
    (f"('/comfyui', 'update-comfyui', {{'stable': True}}), {DISABLE_FOO}", ['update-comfyui', 'disable'], ['comfyui-foo']),
], ids=['only the update', 'the update and a nodepack action'])
def test_on_an_older_comfyui_the_update_stays_scheduled_while_it_runs(actions, scheduled, left):
    data = apply(ONLY_THE_UPDATE + f'''
seen = {{}}
async def while_it_runs(kind, params):
    path = pathlib.Path(core.manager_startup_script_path) / 'reserved-actions.json'
    seen['scheduled while it runs'] = [x['kind'] for x in json.loads(path.read_text())['actions']]
    seen['reported while it runs'] = (pathlib.Path(core.manager_files_path) / 'reserved-actions-result.json').exists()
    return core.ManagedResult('update-comfyui').with_msg('v0.3.60')
core.apply_reserved_action = while_it_runs
left = apply_only_the_update({actions})['left']
emit({{**seen, 'left': left}})
''')
    assert data == {'scheduled while it runs': scheduled, 'reported while it runs': False, 'left': left}


def test_a_snapshot_restore_leaves_comfyui_at_its_commit():
    data = reserve('''
import contextlib, io
comfy = a_comfyui()
before = state(comfy)
snapshot = pathlib.Path(tmp) / 'snapshot.json'
snapshot.write_text(json.dumps({'comfyui': git(comfy, 'rev-parse', 'v0.3.60'), 'cnr_custom_nodes': {}, 'git_custom_nodes': {}, 'file_custom_nodes': []}))
with contextlib.redirect_stdout(io.StringIO()):
    asyncio.run(core.restore_snapshot(str(snapshot), []))
emit({'comfyui unchanged': state(comfy) == before, 'fetched': fetched})
''')
    assert data == {'comfyui unchanged': True, 'fetched': []}


WITH_ITS_CONTEXT = '''
import builtins, importlib, typer
from datetime import datetime, timezone
from typing import List, Optional

CM_CLI_SOURCE = (pathlib.Path(manager_core.__file__).parent.parent / 'cm-cli.py').read_text(encoding='utf-8')

def cm_cli_with_its_context(*names, **namespace):
    found = [node for node in ast.parse(CM_CLI_SOURCE).body if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names
             or isinstance(node, ast.Assign) and any(getattr(x, 'id', None) == 'APPLIED_LABELS' for x in node.targets)]
    for node in found:
        node.decorator_list = []
    scope = {'typer': typer, 'List': List, 'Optional': Optional, 'datetime': datetime, 'timezone': timezone, 'asyncio': asyncio,
             'traceback': __import__('traceback'), 'os': os, 'json': json, 'ast': ast, 'importlib': importlib, 'cm_global': core.cm_global,
             'core': core, 'unified_manager': manager, 'print': core.print, '__file__': str(pathlib.Path(manager_core.__file__).parent.parent / 'cm-cli.py'),
             **namespace}
    exec(compile(ast.Module(found, []), 'cm-cli.py', 'exec'), scope)
    return scope
'''


def test_on_an_older_comfyui_the_start_reads_no_file_of_the_manager_but_the_reserved_update():
    data = apply(WITH_ITS_CONTEXT + '''
comfy = a_comfyui('behind')
core.manager_migration._cached_has_system_user_api = False
the_real_get_config()
user = pathlib.Path(tmp) / 'user'
files = pathlib.Path(core.manager_migration.get_manager_path(str(user)))
(files / 'startup-scripts').mkdir(parents=True)
(files / 'pip_overrides.json').write_text(json.dumps({'comfyui-frontend-package==1.61': 'another-package==1.0'}))
(files / 'pip_blacklist.list').write_text('another-package\\n')
(files / 'pip_auto_fix.list').write_text('another-package==2.0\\n')
(files / 'config.ini').write_text('[default]\\nuse_uv = True\\ndowngrade_blacklist = another-package\\nnetwork_mode = public\\n')
reserved = files / 'startup-scripts' / 'reserved-actions.json'
reserved.write_text(json.dumps({'version': 1, 'actions': [{'key': '/comfyui', 'kind': 'update-comfyui', 'params': {'stable': False}}]}))

opened, loaded, fixers, ran = [], [], [], []
real_open = builtins.open

def watched_open(path, mode='r', *args, **kwargs):
    if str(path).startswith(str(files)) and 'r' in mode:
        opened.append(pathlib.Path(path).relative_to(files).as_posix())
    return real_open(path, mode, *args, **kwargs)

async def reload(*args, **kwargs):
    loaded.append('reload')

async def load_nightly(*args, **kwargs):
    loaded.append('load_nightly')

manager.reload, manager.load_nightly = reload, load_nightly
core.cm_global.pip_overrides, core.cm_global.pip_blacklist, core.cm_global.pip_downgrade_blacklist = {}, set(), []
core.manager_util.PIPFixer = lambda *args: SimpleNamespace(fix_broken=lambda: None)
core.manager_util.get_installed_packages = lambda renew=False: {}
core.manager_funcs.run_script = lambda cmd, cwd='.', env=None: ran.append(cmd) or 0
names = ['Ctx', 'apply_reserved', 'install_script_lines', 'name_the_deletions_left_to_the_start', 'read_downgrade_blacklist']
scope = cm_cli_with_its_context(*names, comfy_path=str(comfy), manager_util=SimpleNamespace(
    PIPFixer=lambda installed, comfyui, path: fixers.append(path) or SimpleNamespace(fix_broken=lambda: None), get_installed_packages=lambda: {}))
scope['cmd_ctx'] = scope['Ctx']()
builtins.open = watched_open
try:
    scope['apply_reserved'](str(reserved), str(user), None, True)
finally:
    builtins.open = real_open
emit({'opened': sorted(set(opened)), 'loaded': loaded, 'fixers': fixers, 'pip': [cmd[-1] for cmd in ran], 'uv': any('uv' in cmd for cmd in ran),
      'reserved left': reserved.exists()})
''')
    assert data == {'opened': ['startup-scripts/reserved-actions.json'], 'loaded': [], 'fixers': [None],
                    'pip': ['comfyui-frontend-package==1.61'], 'uv': False, 'reserved left': False}


def test_an_update_or_a_switch_of_a_comfyui_that_the_start_cannot_carry_out_is_refused():
    data = reserve('''
a_comfyui()
del sys.modules['folder_paths'].get_user_directory
emit({**a_queue(*update_comfyui_route('stable-comfyui')[1]), 'switch': switch_route('v0.3.60'), 'view': view()})
''')
    assert data == {'answers': {'comfyui': 'The Manager cannot update this ComfyUI. Update ComfyUI with git.'}, 'restart': False,
                    'reserved': None, 'unchanged': True, 'switch': [400, None], 'view': {}}


def test_cm_cli_starts_on_a_comfyui_that_cannot_load_extra_model_paths(tmp_path):
    comfyui = tmp_path / 'ComfyUI'
    comfyui.mkdir()
    (comfyui / 'folder_paths.py').write_text(
        f"def get_user_directory():\n    return {str(tmp_path / 'user')!r}\n\n"
        f"def get_folder_paths(name):\n    return [{str(tmp_path / 'custom_nodes')!r}]\n", encoding='utf-8')
    env = {name: value for name, value in os.environ.items() if name not in GIT_LOCATION and name not in ('PYTHONPATH', 'COMFYUI_FOLDERS_BASE_PATH')}
    answer = subprocess.run([sys.executable, str(CM_CLI), '--help'], capture_output=True, text=True, cwd=str(tmp_path), timeout=120,
                            env={**env, 'COMFYUI_PATH': str(comfyui)})
    assert [answer.returncode, 'apply-reserved' in answer.stdout] == [0, True], answer.stderr[-1500:]


def test_the_start_updates_a_comfyui_without_a_master_branch_to_the_newest_release():
    data = apply('''
comfy = a_comfyui()
git(comfy, 'branch', '-m', 'master', 'main')
ran = scripts_run_at_once()
emit({'results': apply(('/comfyui', 'update-comfyui', {'stable': True}))['results'], 'at': git(comfy, 'describe', '--tags'), 'ran': ran})
''')
    assert data == {'results': {'/comfyui': {'kind': 'update-comfyui', 'status': 'success', 'msg': 'v0.3.60'}}, 'at': 'v0.3.60',
                    'ran': ['comfyui-frontend-package==1.60']}


def test_the_start_updates_a_comfyui_at_an_older_release_whose_master_is_at_the_newest_release():
    data = apply('''
comfy = a_comfyui('behind')
git(comfy, 'checkout', '-q', 'v0.3.59')
ran = scripts_run_at_once()
result = apply(('/comfyui', 'update-comfyui', {'stable': True}))
emit({'results': result['results'], 'at': git(comfy, 'describe', '--tags'), 'branch': state(comfy)[1], 'ran': ran})
''')
    assert data == {'results': {'/comfyui': {'kind': 'update-comfyui', 'status': 'success', 'msg': 'v0.3.60'}}, 'at': 'v0.3.60',
                    'branch': 'HEAD', 'ran': ['comfyui-frontend-package==1.60']}


NIGHTLY_FROM = {
    'a clone of a tag': "comfy = a_comfyui()\ncomfy = pathlib.Path(tmp) / 'ComfyUI-of-a-tag'\ngit(tmp, 'clone', '-q', '-b', 'v0.3.59', 'comfyui-remote.git', str(comfy))\ncore.comfy_path = str(comfy)",
    'a local branch named main': "comfy = a_comfyui('master')\ngit(comfy, 'branch', '-m', 'master', 'main')",
    'a release without a local master': "comfy = a_comfyui()\ngit(comfy, 'branch', '-D', 'master')",
    'a remote named otherwise': "comfy = a_comfyui()\ngit(comfy, 'remote', 'rename', 'origin', 'comfy')",
}


@pytest.mark.parametrize('setup', NIGHTLY_FROM)
def test_the_start_switches_comfyui_to_nightly_from_any_checkout(setup):
    data = apply(NIGHTLY_FROM[setup] + '''
ran = scripts_run_at_once()
result = apply(('/comfyui', 'switch-comfyui', {'version': 'nightly'}))
emit({'results': result['results'], 'branch': state(comfy)[1],
      'the remote': git(comfy, 'rev-parse', 'HEAD') == git(pathlib.Path(tmp) / 'comfyui-remote.git', 'rev-parse', 'master'), 'ran': ran})
''')
    assert data == {'results': {'/comfyui': {'kind': 'switch-comfyui', 'status': 'success', 'msg': 'nightly'}}, 'branch': 'master',
                    'the remote': True, 'ran': ['comfyui-frontend-package==1.61']}


def test_the_start_switches_comfyui_to_nightly_on_the_default_branch_of_its_remote():
    data = apply('''
comfy = a_comfyui()
remote = pathlib.Path(tmp) / 'comfyui-remote.git'
git(remote, 'branch', '-m', 'master', 'main')
git(remote, 'symbolic-ref', 'HEAD', 'refs/heads/main')
git(comfy, 'branch', '-D', 'master')
git(comfy, 'remote', 'set-head', 'origin', '-d')
git(comfy, 'fetch', '-q', '--prune', 'origin')
git(comfy, 'remote', 'set-head', 'origin', '-a')
ran = scripts_run_at_once()
result = apply(('/comfyui', 'switch-comfyui', {'version': 'nightly'}))
emit({'results': result['results'], 'branch': state(comfy)[1], 'the remote': git(comfy, 'rev-parse', 'HEAD') == git(remote, 'rev-parse', 'main'),
      'ran': ran})
''')
    assert data == {'results': {'/comfyui': {'kind': 'switch-comfyui', 'status': 'success', 'msg': 'nightly'}}, 'branch': 'main',
                    'the remote': True, 'ran': ['comfyui-frontend-package==1.61']}


@pytest.mark.parametrize('action', [
    "('/comfyui', 'switch-comfyui', {'version': 'nightly'})",
    "('/comfyui', 'update-comfyui', {'stable': False})",
], ids=['a switch to nightly', 'an update under the nightly policy'])
def test_comfyui_goes_to_nightly_from_the_remote_that_master_tracks_when_origin_is_a_fork_with_another_default_branch(action):
    data = apply(f'''
comfy = a_comfyui()
remote = pathlib.Path(tmp) / 'comfyui-remote.git'
git(comfy, 'remote', 'rename', 'origin', 'upstream')
git(tmp, 'clone', '-q', '--bare', str(remote), 'fork.git')
git(pathlib.Path(tmp) / 'fork.git', 'branch', 'my-default', 'v0.3.59')
git(pathlib.Path(tmp) / 'fork.git', 'symbolic-ref', 'HEAD', 'refs/heads/my-default')
git(comfy, 'remote', 'add', 'origin', str(pathlib.Path(tmp) / 'fork.git'))
git(comfy, 'fetch', '-q', 'origin')
git(comfy, 'remote', 'set-head', 'origin', '-a')
scripts_run_at_once()
result = apply({action})
emit({{'status': result['results']['/comfyui']['status'], 'branch': state(comfy)[1],
       'the remote': git(comfy, 'rev-parse', 'HEAD') == git(remote, 'rev-parse', 'master')}})
''')
    assert data == {'status': 'success', 'branch': 'master', 'the remote': True}


def moved_since(version):
    return {'kind': 'switch-comfyui', 'status': 'error',
            'msg': f'ComfyUI moved since the switch to {version} was scheduled, and the switch would now move it to an older version. Schedule it again.'}


SCHEDULED = "action = ('/comfyui', *core.reserved_action('/comfyui').values())"
A_LOCAL_COMMIT = "git(comfy, 'checkout', '-q', '-b', 'local')\n(comfy / 'local.txt').write_text('local')\ngit(comfy, 'add', '.')\ngit(comfy, 'commit', '-q', '-m', 'local')"


@pytest.mark.parametrize('setup, result, moved', [
    (f"comfy = a_comfyui('v0.3.59')\nswitch_route('v0.3.60', allowed=False)\n{SCHEDULED}\ngit(comfy, 'checkout', '-q', 'master')",
     moved_since('v0.3.60'), False),
    (f"comfy = a_comfyui('v0.3.59')\nswitch_route('v0.3.60', allowed=False)\n{SCHEDULED}\n{A_LOCAL_COMMIT}",
     {'kind': 'switch-comfyui', 'status': 'success', 'msg': 'v0.3.60'}, True),
    (f"comfy = a_comfyui('v0.3.60')\nswitch_route('v0.3.59')\n{SCHEDULED}",
     {'kind': 'switch-comfyui', 'status': 'success', 'msg': 'v0.3.59'}, True),
    ("comfy = a_comfyui('v0.3.60')\naction = ('/comfyui', 'switch-comfyui', {'version': 'v0.3.59'})", moved_since('v0.3.59'), False),
    ("comfy = a_comfyui('v0.3.59')\naction = ('/comfyui', 'switch-comfyui', {'version': 'v0.3.60'})",
     {'kind': 'switch-comfyui', 'status': 'success', 'msg': 'v0.3.60'}, True),
], ids=['comfyui moved past the version', 'comfyui moved and the version is still newer', 'comfyui did not move',
        'a reservation without its commit, to an older version', 'a reservation without its commit, to a newer version'])
def test_a_scheduled_switch_is_not_carried_out_when_comfyui_moved_since_and_it_would_now_move_comfyui_to_an_older_version(setup, result, moved):
    data = run(ON_DISK + RESERVED + APPLY + COMFYUI + f'''
scripts_run_at_once()
{setup}
before = state(comfy)
answer = apply(action)['results']['/comfyui']
emit({{'result': answer, 'moved': state(comfy) != before}})
''')
    assert data == {'result': result, 'moved': moved}


def test_a_switch_keeps_a_config_ini_that_is_a_link_and_writes_the_policy_into_its_target():
    data = apply(f'''
comfy = a_comfyui('v0.3.60')
scripts_run_at_once()
the_real_get_config()
target = pathlib.Path(tmp) / 'shared-config.ini'
target.write_text({CONFIG.format('nightly-comfyui')!r})
try:
    pathlib.Path(core.manager_config_path).symlink_to(target)
except OSError as e:
    emit({{'skip': f'a link cannot be made here: {{e}}'}})
else:
    result = apply(scheduled_switch('v0.3.59'))
    emit({{'status': result['results']['/comfyui']['status'], 'link': pathlib.Path(core.manager_config_path).is_symlink(), 'config': config_ini()}})
''')
    if 'skip' in data:
        pytest.skip(data['skip'])
    assert data == {'status': 'success', 'link': True,
                    'config': {'preview_method': 'taesd', 'security_level': 'normal', 'update_policy': 'stable-comfyui'}}


@pytest.mark.skipif(os.name == 'nt' or (hasattr(os, 'geteuid') and os.geteuid() == 0), reason="needs a file that its mode keeps from being read")
def test_a_switch_does_not_replace_a_config_ini_that_it_cannot_read():
    data = apply(f'''
comfy = a_comfyui('v0.3.60')
scripts_run_at_once()
the_real_get_config()
config_ini({CONFIG.format('nightly-comfyui')!r})
action = scheduled_switch('v0.3.59')
pathlib.Path(core.manager_config_path).chmod(0o200)
result = apply(action)
pathlib.Path(core.manager_config_path).chmod(0o644)
emit({{'status': result['results']['/comfyui']['status'], 'config': config_ini()}})
''')
    assert data == {'status': 'error', 'config': {'preview_method': 'taesd', 'security_level': 'normal', 'update_policy': 'nightly-comfyui'}}


def test_cm_cli_update_comfyui_of_a_release_checkout_without_a_remote_says_that_it_failed():
    data = apply('''
comfy = a_comfyui()
git(comfy, 'remote', 'remove', 'origin')
update_comfyui, lines = cm_cli_command('update_comfyui', comfy_path=str(comfy))
update_comfyui()
emit({'lines': lines()})
''')
    assert data == {'lines': ['Updating ComfyUI has failed: No remote to update from']}


DOWNGRADE_BLACKLIST = '''
the_real_get_config()
pathlib.Path(core.manager_config_path).write_text('[default]\\ndowngrade_blacklist = keepme\\n')
ran = scripts_run_at_once()
core.manager_util.get_installed_packages = lambda renew=False: {'keepme': '2.0'}
folder = pack('comfyui-keep', git_url='https://github.com/example/comfyui-keep')
(folder / 'requirements.txt').write_text('keepme==1.0\\n')
'''


def test_cm_cli_post_install_keeps_a_package_that_the_configuration_protects_from_a_downgrade():
    data = apply(WITH_ITS_CONTEXT + DOWNGRADE_BLACKLIST + '''
scope = cm_cli_with_its_context('post_install', 'read_downgrade_blacklist', comfy_path=str(nodes.parent), manager_util=SimpleNamespace(
    PIPFixer=lambda *args: SimpleNamespace(fix_broken=lambda: None), get_installed_packages=lambda: {}))
scope['post_install'](str(folder))
emit({'ran': ran})
''')
    assert data == {'ran': []}


def test_a_command_that_sets_the_user_directory_keeps_a_package_that_its_configuration_protects_from_a_downgrade():
    data = apply(WITH_ITS_CONTEXT + DOWNGRADE_BLACKLIST + '''
scope = cm_cli_with_its_context('Ctx', 'read_downgrade_blacklist', comfy_path=str(nodes.parent))
core.setup_git_executable = lambda: None
scope['Ctx']().set_user_directory(None)
manager.execute_install_script(None, str(folder))
emit({'ran': ran})
''')
    assert data == {'ran': []}



REQUIREMENT_FAILS = '''
ran = scripts_run_at_once()

def run_script(cmd, cwd='.', env=None):
    ran.append(cmd[-1])
    if cmd[-1].startswith('unavailable-package'):
        raise subprocess.CalledProcessError(1, cmd)
    return 0

core.manager_funcs.run_script = run_script
'''


@pytest.mark.parametrize('action, at, msg, now', [
    ("('/comfyui', 'update-comfyui', {'stable': True})", 'v0.3.59',
     "ComfyUI is updated to v0.3.60, but some of its requirements could not be installed: unavailable-package==1.60", 'v0.3.60'),
    ("scheduled_switch('v0.3.59')", 'v0.3.60',
     "ComfyUI is switched to v0.3.59, but some of its requirements could not be installed: unavailable-package==1.59", 'v0.3.59'),
    ("('/comfyui', 'update-comfyui', {'stable': False})", 'v0.3.59',
     "ComfyUI is updated to nightly, but some of its requirements could not be installed: unavailable-package==1.61", 'v0.3.60-1-'),
], ids=['an update to the newest release', 'a switch', 'a nightly update'])
def test_a_requirement_of_comfyui_that_fails_leaves_the_others_installed_and_is_reported(action, at, msg, now):
    data = apply(f'''
comfy = a_comfyui({at!r}, first_requirement='unavailable-package')
{REQUIREMENT_FAILS}
result = apply({action})
emit({{'results': result['results'], 'code': result['code'], 'at': git(comfy, 'describe', '--tags'), 'ran': ran}})
''')
    assert data.pop('at').startswith(now)
    minor = msg.rsplit('==', 1)[1]
    assert data == {'results': {'/comfyui': {'kind': 'switch-comfyui' if 'switch' in action else 'update-comfyui', 'status': 'error', 'msg': msg}}, 'code': 1,
                    'ran': [f'unavailable-package=={minor}', f'comfyui-frontend-package=={minor}']}


PIP_WITH_AN_INDEX = '''
ran, installed, index = scripts_run_at_once(), {}, {'reachable': False}

def run_script(cmd, cwd='.', env=None):
    ran.append(cmd[-1])
    name, version = cmd[-1].split('==')
    if name == 'unavailable-package' and not index['reachable']:
        return 1
    installed[core.manager_util.normalize_pip_name(name)] = version
    return 0

core.manager_funcs.run_script = run_script
core.manager_util.get_installed_packages = lambda renew=False: dict(installed)

def start(stable):
    result = apply(('/comfyui', 'update-comfyui', {'stable': stable}))['results']['/comfyui']
    started = {'status': result['status'], 'msg': result['msg'], 'pip': list(ran)}
    del ran[:]
    return started
'''


@pytest.mark.parametrize('stable, at, version, updated', [
    (True, 'v0.3.59', '1.60', 'ComfyUI is updated to v0.3.60'),
    (False, 'behind', '1.61', 'ComfyUI is updated to nightly'),
], ids=['to the newest release', 'nightly'])
def test_an_update_of_comfyui_that_is_scheduled_again_installs_the_requirements_that_could_not_be_installed(stable, at, version, updated):
    data = apply(f'''
comfy = a_comfyui({at!r}, first_requirement='unavailable-package')
{PIP_WITH_AN_INDEX}
first, still_unreachable = start({stable}), start({stable})
index['reachable'] = True
emit({{'first': first, 'still unreachable': still_unreachable, 'reachable': start({stable}), 'then': start({stable})}})
''')
    could_not = f"some of its requirements could not be installed: unavailable-package=={version}"
    assert data == {
        'first': {'status': 'error', 'msg': f"{updated}, but {could_not}",
                  'pip': [f'unavailable-package=={version}', f'comfyui-frontend-package=={version}']},
        'still unreachable': {'status': 'error', 'msg': f"ComfyUI is already up to date, but {could_not}", 'pip': [f'unavailable-package=={version}']},
        'reachable': {'status': 'success', 'msg': updated.rsplit(' ', 1)[1], 'pip': [f'unavailable-package=={version}']},
        'then': {'status': 'skip', 'msg': 'ComfyUI is already up to date.', 'pip': []}}


def test_cm_cli_update_comfyui_says_which_requirement_of_comfyui_failed():
    data = apply(f'''
comfy = a_comfyui('behind', first_requirement='unavailable-package')
{REQUIREMENT_FAILS}
update_comfyui, lines = cm_cli_command('update_comfyui', comfy_path=str(comfy))
update_comfyui()
emit({{'lines': lines(), 'ran': ran}})
''')
    assert data == {'lines': ['ComfyUI is updated.', 'ERROR: These requirements of ComfyUI could not be installed: unavailable-package==1.61'],
                    'ran': ['unavailable-package==1.61', 'comfyui-frontend-package==1.61']}


MOVED_THEN_FAILED = {
    'no remote branch to update from': ('''
git(pathlib.Path(tmp) / 'comfyui-remote.git', 'update-ref', '-d', 'refs/heads/master')
git(comfy, 'remote', 'set-head', 'origin', '-d')
git(comfy, 'fetch', '-q', '--prune', 'origin')
''', "No branch 'master' on the remote 'origin'"),
    'a pull that fails': ('''
git(comfy, 'branch', '-f', 'master', 'v0.3.60')

def pull_that_fails(path):
    raise ValueError(f"Failed to pull: {path}")

core.git_pull = pull_that_fails
''', "Failed to pull: <tmp>/ComfyUI"),
}


@pytest.mark.parametrize('failure', MOVED_THEN_FAILED)
def test_a_nightly_update_that_fails_after_it_left_a_release_puts_comfyui_back_where_it_was(failure):
    data = apply(f'''
comfy = a_comfyui()
{MOVED_THEN_FAILED[failure][0]}
before = state(comfy)
ran = scripts_run_at_once()
result = apply(('/comfyui', 'update-comfyui', {{'stable': False}}))
emit(json.loads(json.dumps({{'results': result['results'], 'comfyui as it was': state(comfy) == before, 'state': state(comfy)[1:], 'ran': ran}}).replace(tmp, '<tmp>')))
''')
    assert data == {'results': {'/comfyui': {'kind': 'update-comfyui', 'status': 'error', 'msg': MOVED_THEN_FAILED[failure][1]}},
                    'comfyui as it was': True, 'state': ['HEAD', ''], 'ran': []}


def test_the_start_updates_comfyui_from_the_remote_that_its_master_tracks():
    data = apply('''
comfy = a_comfyui()
git(comfy, 'remote', 'add', 'upstream', str(pathlib.Path(tmp) / 'comfyui-remote.git'))
git(comfy, 'fetch', '-q', 'upstream')
git(comfy, 'branch', '--set-upstream-to=upstream/master', 'master')
unreachable(comfy)
ran = scripts_run_at_once()
result = apply(('/comfyui', 'update-comfyui', {'stable': True}))
emit({'results': result['results'], 'at': git(comfy, 'describe', '--tags'), 'ran': ran})
''')
    assert data == {'results': {'/comfyui': {'kind': 'update-comfyui', 'status': 'success', 'msg': 'v0.3.60'}}, 'at': 'v0.3.60',
                    'ran': ['comfyui-frontend-package==1.60']}


def test_a_switch_of_comfyui_to_nightly_without_a_remote_is_refused_and_reserves_nothing():
    data = reserve('''
comfy = a_comfyui()
git(comfy, 'remote', 'remove', 'origin')
emit({'answer': switch_route('nightly'), 'view': view()})
''')
    assert data == {'answer': [400, None], 'view': {}}


def test_a_switch_of_comfyui_to_a_tag_needs_no_remote():
    data = reserve('''
comfy = a_comfyui()
git(comfy, 'remote', 'remove', 'origin')
emit({'answer': switch_route('v0.3.60'), 'view': view()})
''')
    assert data == {'answer': [200, None], 'view': {'/comfyui': switch('v0.3.60')}}


def test_a_nightly_update_of_a_master_ahead_of_its_remote_says_it_is_up_to_date_and_installs_nothing():
    data = apply('''
comfy = a_comfyui('master')
(comfy / 'local.txt').write_text('a local commit')
git(comfy, 'add', '.')
git(comfy, 'commit', '-q', '-m', 'local')
before = state(comfy)
ran = scripts_run_at_once()
core.manager_util.get_installed_packages = lambda renew=False: {'comfyui_frontend_package': '1.61'}
result = apply(('/comfyui', 'update-comfyui', {'stable': False}))
emit({'results': result['results'], 'unchanged': state(comfy) == before, 'ran': ran})
''')
    assert data == {'results': {'/comfyui': {'kind': 'update-comfyui', 'status': 'skip', 'msg': 'ComfyUI is already up to date.'}},
                    'unchanged': True, 'ran': []}


def test_a_fetch_that_meets_a_dubious_owner_marks_the_repository_safe_and_fetches_again():
    data = apply('''
comfy = a_comfyui('behind')
ran, marked, tries = scripts_run_at_once(), [], []
fetch = core.git.Remote.fetch

def fetch_of_a_dubious_owner(self, *args, **kwargs):
    tries.append(self.name)
    if not marked:
        raise core.git.GitCommandError(['git', 'fetch'], 128, stderr="fatal: detected dubious ownership in repository")
    return fetch(self, *args, **kwargs)

core.git.Remote.fetch = fetch_of_a_dubious_owner
run = subprocess.run
subprocess.run = lambda cmd, *args, **kwargs: marked.append(cmd) if cmd[:2] == ['git', 'config'] else run(cmd, *args, **kwargs)
result = apply(('/comfyui', 'update-comfyui', {'stable': False}))
subprocess.run = run
emit({'results': result['results'], 'marked': marked, 'comfy': str(comfy), 'tries': tries})
''')
    assert data['results'] == {'/comfyui': {'kind': 'update-comfyui', 'status': 'success', 'msg': 'nightly'}}
    assert data['marked'] == [['git', 'config', '--global', '--add', 'safe.directory', data['comfy'].replace('\\', '/')]]
    assert data['tries'] == ['origin', 'origin']
