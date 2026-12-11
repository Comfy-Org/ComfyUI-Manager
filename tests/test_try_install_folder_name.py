"""An extension that asks for a node pack of a dotted repository name finds the installed pack.

An extension asks through `cm.try-install-custom-node` for the node pack of a URL in the node
list. The server sends the request on only for a pack that is installed, enabled or disabled, so
the user can enable it. A pack is cloned into the folder of the whole repository name, so
`https://github.com/grp/zz.pack` lives in `custom_nodes/zz.pack`, not in `custom_nodes/zz`.
"""
import pytest

from test_install_flags_config import _run_child

SCRIPT = '''
import pathlib, shutil
core = manager_core

nodes = pathlib.Path(tmp) / 'custom_nodes'
sys.modules['folder_paths'].get_folder_paths = lambda name: [str(nodes)]

def lookup(url, folder):
    shutil.rmtree(nodes, ignore_errors=True)
    nodes.mkdir()
    if folder:
        (nodes / folder).mkdir(parents=True)
    data = {'custom_nodes': [{'title': 'zz.pack', 'files': [url]}]}
    found = core.lookup_customnode_by_url(data, url)
    return found and found['installed']

out = {}
for url in ['https://github.com/grp/zz.pack', 'https://github.com/grp/zz.pack.git']:
    for folder in ['zz.pack', '.disabled/zz.pack', 'zz.pack.disabled', None]:
        out[url + ' in ' + str(folder)] = lookup(url, folder)
print(json.dumps(out))
'''


@pytest.fixture(scope='module')
def found():
    return _run_child(SCRIPT)


URLS = ['https://github.com/grp/zz.pack', 'https://github.com/grp/zz.pack.git']


@pytest.mark.parametrize('url', URLS)
def test_pack_installed_in_the_folder_of_the_repository_name_is_found(found, url):
    assert found[url + ' in zz.pack'] == 'True'


@pytest.mark.parametrize('folder', ['.disabled/zz.pack', 'zz.pack.disabled'])
@pytest.mark.parametrize('url', URLS)
def test_disabled_pack_in_the_folder_of_the_repository_name_is_found(found, url, folder):
    assert found[url + ' in ' + folder] == 'Disabled'


@pytest.mark.parametrize('url', URLS)
def test_pack_that_is_not_installed_is_not_found(found, url):
    assert found[url + ' in None'] is None
