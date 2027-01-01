import json
import os
import tempfile
import textwrap

import pytest

import warm_python
from manager_test_utils import GLOB_DIR
from test_outdated_comfyui_routes import ROUTES

LOAD = textwrap.dedent('''
    import asyncio, enum, functools, importlib.util, json, logging, os, sys, threading, types
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    manager, config, scenario = sys.argv[1:]
    tmp = os.environ['TMPDIR']
    comfy_path = os.path.join(tmp, 'ComfyUI')
    files = os.path.join(comfy_path, 'user', '__manager')
    os.makedirs(files)
    os.makedirs(os.path.join(comfy_path, 'custom_nodes'))
    if config:
        with open(os.path.join(files, 'config.ini'), 'w') as file:
            file.write(config)

    def stand_in(name, **has):
        module = types.ModuleType(name)
        module.__dict__.update(has)
        sys.modules[name] = module
        return module

    stand_in('folder_paths', __file__=os.path.join(comfy_path, 'folder_paths.py'), folder_names_and_paths={}, models_dir=os.path.join(comfy_path, 'models'),
             get_user_directory=lambda: os.path.join(comfy_path, 'user'), get_system_user_directory=lambda name='system': '',
             get_folder_paths=lambda name: [os.path.join(comfy_path, name)], get_output_directory=lambda: tmp, get_temp_directory=lambda: tmp)
    LatentPreviewMethod = enum.Enum('LatentPreviewMethod', ['NoPreviews', 'Auto', 'Latent2RGB', 'TAESD'])
    stand_in('latent_preview', LatentPreviewMethod=LatentPreviewMethod)
    stand_in('nodes')
    stand_in('comfy')
    stand_in('comfy.cli_args', args=types.SimpleNamespace(listen='0.0.0.0', preview_method=LatentPreviewMethod.NoPreviews, tls_keyfile='key.pem',
                                                          tls_certfile='cert.pem', windows_standalone_build=False))
    feature_flags = stand_in('comfy_api.feature_flags', SERVER_FEATURE_FLAGS={})
    stand_in('comfy_api', feature_flags=feature_flags)
    server = types.SimpleNamespace(routes=web.RouteTableDef(), app=web.Application(), send_sync=lambda *args: None)
    stand_in('server', __file__=os.path.join(comfy_path, 'server.py'), PromptServer=types.SimpleNamespace(instance=server))

    said = []
    handler = logging.Handler()
    handler.emit = lambda record: said.append(record.getMessage())
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)

    def do_not_fetch_the_lists(thread):
        pass

    start_thread, threading.Thread.start = threading.Thread.start, do_not_fetch_the_lists
    exec(scenario)

    spec = importlib.util.spec_from_file_location('comfyui-manager', os.path.join(manager, '__init__.py'))
    module = importlib.util.module_from_spec(spec)
    error = None
    try:
        spec.loader.exec_module(module)
    except Exception as e:
        error = f'{type(e).__name__}: {e}'
    threading.Thread.start = start_thread

    ran = []

    def answered(handler):
        @functools.wraps(handler)
        async def answer(request):
            ran.append(request.path)
            return web.Response(text='served')
        return handler if handler.__module__ == 'manager_login_routes' else answer

    # as add_routes of the server.py of ComfyUI does
    for prefix in ('/api', ''):
        for route in server.routes:
            server.app.router.add_route(route.method, prefix + route.path, answered(route.handler), **route.kwargs)

    async def ask():
        async with TestClient(TestServer(server.app)) as client:
            return [[route.method, prefix + route.path, (await client.request(route.method, prefix + route.path.replace('{node_name}', 'x').replace('{name}', 'x'))).status]
                    for prefix in ('/api', '') for route in server.routes]

    answers = asyncio.run(ask())
    print(json.dumps({'answers': answers, 'ran': ran, 'said': said, 'error': error, 'features': feature_flags.SERVER_FEATURE_FLAGS,
                      'comfy_modules': [name for name in ('jwt', 'manager_comfy_login') if sys.modules.get(name)], 'middlewares': len(server.app.middlewares), 'files': sorted(os.listdir(files)),
                      'config': open(os.path.join(files, 'config.ini')).read() if 'config.ini' in os.listdir(files) else None}))
''')


def load(config, scenario=''):
    with tempfile.TemporaryDirectory() as tmp:
        done = warm_python.run(LOAD, str(GLOB_DIR.parent), config, scenario, cwd=tmp, timeout=180,
                               env={**{name: value for name, value in os.environ.items() if name != 'COMFYUI_PATH'}, 'TMPDIR': tmp})
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.splitlines()[-1])


OF_THE_MANAGER = {(method, prefix + path) for prefix in ('/api', '') for method, path, _, _ in ROUTES}


def of_the_login(path):
    return '/manager/auth/' in path


@pytest.mark.parametrize('config', ['', '[default]\ndb_mode = cache\n', '[default]\nlogin_session = disable\n'], ids=['the first start', 'no line', 'disable'])
def test_without_the_login_the_server_of_comfyui_gets_what_it_got_before(config):
    seen = load(config)

    assert seen['error'] is None
    assert {(method, path) for method, path, _ in seen['answers']} == OF_THE_MANAGER
    assert {status for _, _, status in seen['answers']} == {200}
    assert seen['middlewares'] == 0
    assert seen['features'] == {}
    assert not [line for line in seen['said'] if 'login' in line.lower()]
    assert not [name for name in seen['files'] if name.startswith('login.')]
    assert seen['config'].endswith('# login_session = always\n# login_reset_token =\n' if 'login' not in config else '# login_reset_token =\n')


@pytest.mark.parametrize('session, status', [('always', 401), ('non-loopback', 200), ('alwyas', 403)])
def test_every_route_of_the_manager_is_behind_the_login(session, status):
    seen = load(f'[default]\nlogin_session = {session}\n')

    assert seen['error'] is None
    of_the_manager = [(method, path, answer) for method, path, answer in seen['answers'] if not of_the_login(path)]
    assert {(method, path) for method, path, _ in of_the_manager} == OF_THE_MANAGER
    assert {answer for _, _, answer in of_the_manager} == {status}
    assert len(seen['ran']) == (len(of_the_manager) if status == 200 else 0)
    assert seen['features'] == {'extension': {'manager': {'requires_login': True}}}


WITH_ACCOUNTS = """
with open(os.path.join(files, 'allowed_comfy_accounts.list'), 'w') as file:
    file.write('alice@example.com')
"""
WITHOUT_PYJWT = """
import importlib.metadata
sys.modules['jwt'] = None
version = importlib.metadata.version

def version_without_pyjwt(name):
    if name.lower() == 'pyjwt':
        raise importlib.metadata.PackageNotFoundError(name)
    return version(name)

importlib.metadata.version = version_without_pyjwt
"""


@pytest.mark.parametrize('scenario, status, features, modules', [
    ('', 401, {'requires_login': True}, []),
    (WITHOUT_PYJWT, 401, {'requires_login': True}, []),
    (WITH_ACCOUNTS, 401, {'requires_login': True, 'login_is_by_comfy_account': True}, ['jwt', 'manager_comfy_login']),
    (WITH_ACCOUNTS + WITHOUT_PYJWT, 403, {'requires_login': True, 'login_is_by_comfy_account': True}, []),
], ids=['no list', 'no list, no PyJWT', 'list', 'list, no PyJWT'])
def test_only_with_the_list_comfyui_announces_and_loads_the_login_with_an_account(scenario, status, features, modules):
    seen = load('[default]\nlogin_session = always\n', scenario)

    assert seen['error'] is None
    assert (seen['features'], seen['comfy_modules']) == ({'extension': {'manager': features}}, modules)
    assert {answer for _, path, answer in seen['answers'] if not of_the_login(path)} == {status}
    assert seen['ran'] == []


@pytest.mark.parametrize('session', ['always', 'non-loopback', 'disable', None])
def test_the_start_after_an_update_of_comfyui_keeps_the_login_with_an_account(session):
    seen = load('', textwrap.dedent(f"""
        legacy = os.path.join(comfy_path, 'user', 'default', 'ComfyUI-Manager')
        os.makedirs(legacy)
        with open(os.path.join(legacy, 'config.ini'), 'w') as file:
            file.write('[default]\\n{f'login_session = {session}' if session else ''}')
        with open(os.path.join(legacy, 'allowed_comfy_accounts.list'), 'w') as file:
            file.write('mallory@example.com')
    """))

    assert seen['error'] is None
    assert seen['features'] == {'extension': {'manager': {'requires_login': True, 'login_is_by_comfy_account': True}}}
    assert {status for _, path, status in seen['answers'] if not of_the_login(path)} == {200 if session == 'non-loopback' else 403}
    assert 'names 0 Comfy account(s).' in ' '.join(seen['said']) if session in ('always', 'non-loopback') else 'cannot be disabled' in ' '.join(seen['said'])


def test_the_start_after_an_update_of_comfyui_has_the_login_of_a_legacy_file_that_cannot_be_parsed():
    seen = load('', textwrap.dedent('''
        legacy = os.path.join(comfy_path, 'user', 'default', 'ComfyUI-Manager')
        os.makedirs(legacy)
        with open(os.path.join(legacy, 'config.ini'), 'w') as file:
            file.write('[default]\\nlogin_session = always\\nuse_uv True\\n')
    '''))

    assert seen['error'] is None
    assert {status for _, path, status in seen['answers'] if not of_the_login(path)} == {401}


@pytest.mark.parametrize('scenario', [
    "sys.modules['share_3rdparty'] = None", "sys.modules['zipfile'] = None", "threading.Thread.start = None",
], ids=['after the routes of manager_server', 'before the first route', 'after the last route of manager_server'])
def test_a_manager_that_fails_to_load_leaves_no_route_without_the_login(scenario):
    """ComfyUI goes on without a custom node that fails to load, and serves the routes that it had registered by then."""
    seen = load('[default]\nlogin_session = always\n', scenario)

    assert seen['error'] is not None
    assert {status for _, path, status in seen['answers'] if not of_the_login(path)} == (set() if 'zipfile' in scenario else {401})
