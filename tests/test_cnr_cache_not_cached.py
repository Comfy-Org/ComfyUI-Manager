"""Issue #3830: a fresh cache-mode reload with no downloaded registry cache
silently resolves no registry nodes, so a registry-only pack reads as
"not found" with nothing telling the user the list was never downloaded.

Pins the not-cached + dont_wait path of cnr_utils._get_cnr_data and the
two controls around it (expired cache still serves the stale file,
dont_wait=False still fetches).
"""


from test_install_flags_config import _run_child


PRELUDE = '''
import asyncio, contextlib, io, json, os, pathlib
import cnr_utils, manager_util
core = manager_core
'''
CM_CLI = '''
import runpy
utils = types.ModuleType('utils')
utils.extra_config = types.ModuleType('utils.extra_config')
sys.modules['utils'] = utils
sys.modules['utils.extra_config'] = utils.extra_config
runpy.run_path(str(pathlib.Path(manager_core.__file__).parent.parent / 'cm-cli.py'), run_name='cm_cli')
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


def test_not_cached_dont_wait_tells_the_user_the_registry_was_never_downloaded():
    data = run(CM_CLI + '''
manager_util.get_cache_state = lambda uri: 'not-cached'
out = io.StringIO()
with contextlib.redirect_stdout(out):
    result = asyncio.run(cnr_utils._get_cnr_data(cache_mode=True, dont_wait=True))
print(json.dumps({'result': result, 'out': out.getvalue()}))
''')
    assert data['result'] == {}
    assert 'not been downloaded' in data['out'], data
    assert 'nodepacks that are only in the registry cannot be looked up' in data['out'], data


def test_the_line_names_a_way_to_download_the_cache():
    data = run(CM_CLI + '''
manager_util.get_cache_state = lambda uri: 'not-cached'
out = io.StringIO()
with contextlib.redirect_stdout(out):
    asyncio.run(cnr_utils._get_cnr_data(cache_mode=True, dont_wait=True))
print(json.dumps({'out': out.getvalue()}))
''')
    assert 'A cm-cli command with `--mode remote` downloads it.' in data['out'], data


def test_not_cached_dont_wait_says_it_once_per_process():
    data = run(CM_CLI + '''
manager_util.get_cache_state = lambda uri: 'not-cached'
out = io.StringIO()
with contextlib.redirect_stdout(out):
    results = [asyncio.run(cnr_utils._get_cnr_data(cache_mode=True, dont_wait=True)) for _ in range(3)]
print(json.dumps({'results': results, 'out': out.getvalue()}))
''')
    assert data['results'] == [{}, {}, {}]
    assert data['out'].count('not been downloaded') == 1, data


def test_not_cached_dont_wait_says_nothing_outside_cm_cli():
    data = run('''
manager_util.get_cache_state = lambda uri: 'not-cached'
out = io.StringIO()
with contextlib.redirect_stdout(out):
    result = asyncio.run(cnr_utils._get_cnr_data(cache_mode=True, dont_wait=True))
print(json.dumps({'result': result, 'out': out.getvalue()}))
''')
    assert data == {'result': {}, 'out': ''}


def test_expired_cache_dont_wait_still_serves_the_stale_file():
    data = run(CM_CLI + '''
cache_file = pathlib.Path(tmp) / 'cnr.json'
cache_file.write_text(json.dumps({'nodes': [{'id': 'fixture-node'}]}))
manager_util.get_cache_path = lambda uri: str(cache_file)
manager_util.get_cache_state = lambda uri: 'expired'
out = io.StringIO()
with contextlib.redirect_stdout(out):
    result = asyncio.run(cnr_utils._get_cnr_data(cache_mode=True, dont_wait=True))
print(json.dumps({'result': result, 'out': out.getvalue()}))
''')
    assert data['result'] == [{'id': 'fixture-node'}]
    assert 'not been downloaded' not in data['out'], data


def test_not_cached_dont_wait_false_still_fetches():
    data = run('''
manager_util.get_cache_state = lambda uri: 'not-cached'
manager_util.save_to_cache = lambda *a, **k: None
core.get_comfyui_tag = lambda: 'test'
core.get_current_comfyui_ver = lambda: 'test'
calls = []
async def fake_fetch(uri, **kwargs):
    calls.append(uri)
    return {'totalPages': 1, 'nodes': [{'id': 'fixture-node'}]}
manager_util.get_data_with_cache = fake_fetch
out = io.StringIO()
with contextlib.redirect_stdout(out):
    result = asyncio.run(cnr_utils._get_cnr_data(cache_mode=True, dont_wait=False))
print(json.dumps({'ids': [x['id'] for x in result], 'calls': len(calls)}))
''')
    assert data['ids'] == ['fixture-node']
    assert data['calls'] == 1
