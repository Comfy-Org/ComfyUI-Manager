"""Typed node names are matched to their CNR id's own case.

``cm-cli install ComfyUI-Custom-Scripts`` used to print the available
versions and install nothing (issue #1986): the CNR map lookups accept
any case, but the name as typed was passed on to the CNR install
endpoint, which answers 404 "Node not found" unless the id is cased
exactly as registered. Resolution and install now canonicalize the
name to the id stored in the CNR map first. Ids whose registered case
is mixed (such as ``000_ComfyUI-Optim``) keep that case: the stored
key wins, it is not lowercased. Explicit ``@unknown`` specs,
guesses or installs for an already installed unknown pack, and bare or
guess-mode ``@latest`` names for an already installed nightly pack keep
the typed folder-cased name instead, because those installed-state
dicts can be plain case-sensitive dicts keyed by folder name.
"""

import pytest

from test_install_flags_config import _run_child

SCRIPT = '''
import asyncio
from types import SimpleNamespace

core = manager_core
manager = core.UnifiedManager()
manager.cnr_map['comfyui-custom-scripts'] = {
    'id': 'comfyui-custom-scripts',
    'latest_version': {'version': '1.2.5'},
}
manager.cnr_map['000_ComfyUI-Optim'] = {
    'id': '000_ComfyUI-Optim',
    'latest_version': {'version': '2.0.0'},
}
manager.cnr_map['comfyui-foo'] = {
    'id': 'comfyui-foo',
    'latest_version': {'version': '3.0.0'},
}
manager.active_nodes['comfyui-custom-scripts'] = ('1.2.4', '/tmp/custom_nodes/comfyui-custom-scripts')

def spec(text, guess_mode=None):
    result = manager.resolve_node_spec(text, guess_mode=guess_mode)
    return list(result) if result is not None else None

out = {}
out['mixed bare'] = spec('ComfyUI-Custom-Scripts')
out['upper latest'] = spec('COMFYUI-CUSTOM-SCRIPTS@latest')
out['lowercase to mixed stored id'] = spec('000_comfyui-optim')
out['unknown pack'] = spec('No-Such-Pack')
out['active mixed'] = spec('ComfyUI-Custom-Scripts', guess_mode='active')

captured = {}

def fake_install_info(node_id, version_spec):
    captured['id'] = node_id
    captured['version'] = version_spec
    return SimpleNamespace(version='3.0.0', download_url='https://example.invalid/node.zip',
                           status='NodeVersionStatusActive')

def fake_cnr_install(node_id, node_info, instant_execution=False, no_deps=False, return_postinstall=False):
    captured['install_id'] = node_id
    return SimpleNamespace(result=True, action='install-cnr', to_path='/tmp/custom_nodes/comfyui-foo')

manager._get_cnr_install_info = fake_install_info
manager._cnr_install = fake_cnr_install
res = asyncio.run(manager.install_by_id('ComfyUI-Foo', None))
out['install captured'] = dict(captured)
out['install result'] = [res.result, res.action]
out['active foo keys'] = [k for k in manager.active_nodes.keys() if k.lower() == 'comfyui-foo']

manager.cnr_map['comfyui-bar'] = {
    'id': 'comfyui-bar',
    'latest_version': {'version': '4.0.0'},
}
manager.unknown_active_nodes['ComfyUI-Bar'] = ('https://example.invalid/bar.git', '/tmp/custom_nodes/ComfyUI-Bar')
manager.cnr_map['comfyui-baz'] = {
    'id': 'comfyui-baz',
    'latest_version': {'version': '5.0.0'},
}
manager.unknown_inactive_nodes['ComfyUI-Baz'] = ('https://example.invalid/baz.git', '/tmp/custom_nodes/ComfyUI-Baz')
out['unknown active guess'] = spec('ComfyUI-Bar', guess_mode='active')
out['unknown explicit'] = spec('ComfyUI-Bar@unknown')
out['unknown inactive guess'] = spec('ComfyUI-Baz', guess_mode='inactive')

def fake_git_install(node_id, version_spec, repo_url, instant_execution=False, no_deps=False, return_postinstall=False):
    captured['git_id'] = node_id
    captured['git_version'] = version_spec
    return SimpleNamespace(result=True, action='install-git', to_path='/tmp/custom_nodes/' + node_id)

manager._install_git = fake_git_install
res_unknown = asyncio.run(manager.install_by_id('ComfyUI-Bar', 'unknown', repo_url='https://example.invalid/bar.git'))
out['unknown install'] = [res_unknown.result, res_unknown.action, getattr(res_unknown, 'target', None)]
out['unknown install git id'] = captured.get('git_id')

out['unknown latest active guess'] = spec('ComfyUI-Bar@latest', guess_mode='active')
out['unknown latest inactive guess'] = spec('ComfyUI-Baz@latest', guess_mode='inactive')
out['unknown bare spec'] = spec('ComfyUI-Bar')

manager.cnr_map['comfyui-night'] = {
    'id': 'comfyui-night',
    'latest_version': {'version': '6.0.0'},
}
# reload() replaces active_nodes with a plain dict, so installed keys are
# case-sensitive from then on, including a nightly pack installed as typed
manager.active_nodes = {'ComfyUI-Night': ('nightly', '/tmp/custom_nodes/ComfyUI-Night')}
captured.clear()
res_nightly = asyncio.run(manager.install_by_id('ComfyUI-Night', None))
out['nightly bare spec'] = spec('ComfyUI-Night')
out['nightly bare install'] = [res_nightly.result, res_nightly.action, getattr(res_nightly, 'target', None)]
out['nightly bare captured'] = dict(captured)

manager.cnr_map['comfyui-night-inactive'] = {
    'id': 'comfyui-night-inactive',
    'latest_version': {'version': '7.0.0'},
}
# reload() also replaces nightly_inactive_nodes with a plain dict
manager.nightly_inactive_nodes = {'ComfyUI-Night-Inactive': '/tmp/custom_nodes/ComfyUI-Night-Inactive'}
out['nightly latest active guess'] = spec('ComfyUI-Night@latest', guess_mode='active')
out['nightly latest inactive guess'] = spec('ComfyUI-Night-Inactive@latest', guess_mode='inactive')
out['nightly latest no guess'] = spec('ComfyUI-Night@latest')

manager.active_nodes = {'ComfyUI-Foo': ('nightly', '/tmp/custom_nodes/ComfyUI-Foo')}
captured.clear()

def fake_disable_for_replacement(node_id, to_path):
    captured['disable_id'] = node_id
    captured['disable_path'] = to_path
    manager.active_nodes.pop(node_id, None)
    return SimpleNamespace(result=True)

manager.disable_for_replacement = fake_disable_for_replacement
res_explicit = asyncio.run(manager.install_by_id('comfyui-foo', '3.0.0'))
out['explicit after nightly disable id'] = captured.get('disable_id')
out['explicit after nightly disable path'] = captured.get('disable_path')
out['explicit after nightly captured'] = dict(captured)
out['explicit after nightly result'] = [res_explicit.result, res_explicit.action]
out['explicit after nightly active keys'] = [k for k in manager.active_nodes.keys() if k.lower() == 'comfyui-foo']
print(json.dumps(out))
'''


@pytest.fixture(scope='module')
def resolved():
    return _run_child(SCRIPT)


def test_bare_mixed_case_name_resolves_to_the_registered_id(resolved):
    assert resolved['mixed bare'] == ['comfyui-custom-scripts', '1.2.5', False]


def test_latest_spec_resolves_to_the_registered_id(resolved):
    assert resolved['upper latest'] == ['comfyui-custom-scripts', '1.2.5', True]


def test_mixed_case_registered_id_keeps_its_case(resolved):
    assert resolved['lowercase to mixed stored id'] == ['000_ComfyUI-Optim', '2.0.0', False]


def test_unknown_name_is_kept_as_typed(resolved):
    assert resolved['unknown pack'] == ['No-Such-Pack', 'unknown', False]


def test_active_guess_matches_regardless_of_case(resolved):
    assert resolved['active mixed'] == ['comfyui-custom-scripts', '1.2.4', False]


def test_install_uses_the_registered_id_for_the_cnr_lookup(resolved):
    assert resolved['install captured'] == {'id': 'comfyui-foo', 'version': '3.0.0', 'install_id': 'comfyui-foo'}
    assert resolved['install result'] == [True, 'install-cnr']
    assert resolved['active foo keys'] == ['comfyui-foo']


def test_unknown_active_guess_keeps_folder_case(resolved):
    assert resolved['unknown active guess'] == ['ComfyUI-Bar', 'unknown', False]


def test_explicit_unknown_spec_keeps_folder_case(resolved):
    assert resolved['unknown explicit'] == ['ComfyUI-Bar', 'unknown', True]


def test_unknown_inactive_guess_keeps_folder_case(resolved):
    assert resolved['unknown inactive guess'] == ['ComfyUI-Baz', 'unknown', False]


def test_unknown_install_skips_the_installed_folder_pack(resolved):
    assert resolved['unknown install'] == [True, 'skip', 'ComfyUI-Bar@unknown']
    assert resolved['unknown install git id'] is None


def test_unknown_latest_active_guess_keeps_folder_case(resolved):
    assert resolved['unknown latest active guess'] == ['ComfyUI-Bar', 'unknown', True]


def test_unknown_latest_inactive_guess_keeps_folder_case(resolved):
    assert resolved['unknown latest inactive guess'] == ['ComfyUI-Baz', 'unknown', True]


def test_nightly_bare_install_skips_the_installed_nightly_pack(resolved):
    assert resolved['nightly bare install'] == [True, 'skip', None]
    assert resolved['nightly bare captured'] == {}


def test_unknown_bare_spec_keeps_folder_case(resolved):
    assert resolved['unknown bare spec'] == ['ComfyUI-Bar', '4.0.0', False]


def test_nightly_bare_spec_keeps_folder_case(resolved):
    assert resolved['nightly bare spec'] == ['ComfyUI-Night', '6.0.0', False]


def test_nightly_latest_active_guess_keeps_folder_case(resolved):
    assert resolved['nightly latest active guess'] == ['ComfyUI-Night', 'nightly', True]


def test_nightly_latest_inactive_guess_keeps_folder_case(resolved):
    assert resolved['nightly latest inactive guess'] == ['ComfyUI-Night-Inactive', 'nightly', True]


def test_nightly_latest_without_guess_still_canonicalizes(resolved):
    assert resolved['nightly latest no guess'] == ['comfyui-night', '6.0.0', True]


def test_explicit_version_after_nightly_disables_the_typed_nightly_pack(resolved):
    assert resolved['explicit after nightly disable id'] == 'ComfyUI-Foo'
    assert resolved['explicit after nightly disable path'].endswith('/ComfyUI-Foo')
    assert resolved['explicit after nightly result'] == [True, 'install-cnr']
    assert resolved['explicit after nightly captured']['id'] == 'comfyui-foo'
    assert resolved['explicit after nightly captured']['install_id'] == 'comfyui-foo'
    assert resolved['explicit after nightly active keys'] == ['comfyui-foo']
