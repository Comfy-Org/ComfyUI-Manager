import pytest

from test_cm_cli_all import PACKS
from test_snapshot_restore_pins import run

INSTALLED = PACKS + '''
def pack(folder, name):
    (nodes / folder).mkdir(parents=True)
    (nodes / folder / 'pyproject.toml').write_text(f'[project]\\nname = "{name}"\\nversion = "1.0.0"\\n')
    (nodes / folder / '.tracking').write_text('pyproject.toml')

pack('on-pack', 'on-pack')
pack('.disabled/Off-pack@1_0_0', 'Off-pack')
core.folder_paths.get_folder_paths = lambda kind: [str(nodes)]
cnr_utils.get_cnr_data = AsyncMock(return_value=[{'id': x, 'latest_version': {'version': '1.0.0'}} for x in ('on-pack', 'Off-pack')])
cnr_utils.install_node = Mock(return_value=None)
asyncio.run(core.UnifiedManager.reload(manager, 'cache'))

scope, said = cm_cli('install_node', 'uninstall_node', 'disable_node', 'enable_node')
scope['core'] = core
scope['show_versions'] = Mock()
'''


@pytest.mark.parametrize('act, name, line', [
    ('install_node', 'On-pack', '[ SKIP ] on-pack => Already installed'),
    ('disable_node', 'On-pack', '[DISABLED] on-pack'),
    ('uninstall_node', 'On-pack', '[UNINSTALLED] On-pack'),
    ('enable_node', 'off-pack', '[ENABLED] Off-pack'),
])
def test_an_installed_nodepack_is_found_by_its_id_in_any_letter_case(act, name, line):
    assert run(INSTALLED + f'''
scope[{act!r}]({name!r})
print(json.dumps(said()))
''') == [line]


@pytest.mark.parametrize('act, name, asked', [
    ('update_node', 'On-pack', ['on-pack', None]),
    ('install_node', 'On-pack@2.0.0', ['on-pack', '2.0.0']),
    ('install_node', 'New-pack@2.0.0', ['new-pack', '2.0.0']),
])
def test_the_registry_is_asked_with_its_own_id(act, name, asked):
    assert run(INSTALLED + f'''
manager.cnr_map['new-pack'] = {{'id': 'new-pack', 'latest_version': {{'version': '2.0.0'}}}}
scope, _ = cm_cli('install_node', 'update_node')
scope.update(core=core, show_versions=Mock())
scope[{act!r}]({name!r})
print(json.dumps(cnr_utils.install_node.call_args.args))
''') == asked
