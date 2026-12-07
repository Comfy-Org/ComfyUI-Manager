import asyncio

import pytest

import test_invalid_installation
from test_invalid_installation import FOO_URL, REGISTRY, core, custom_nodes, reload  # noqa: F401 -- fixtures

NO_REPOSITORY = {'id': 'zz-norepo', 'name': 'ZZ Norepo', 'repository': '', 'publisher': {'name': 'example'}, 'description': '',
                 'latest_version': {'version': '1.0.0'}}


@pytest.fixture(params=[False, True], ids=['before the list of the page', 'after the list of the page'])
def manager(request, core, custom_nodes, monkeypatch):  # noqa: F811
    monkeypatch.setattr(test_invalid_installation, 'REGISTRY', REGISTRY + [NO_REPOSITORY])
    manager = reload(core)
    if request.param:
        asyncio.run(core.get_unified_total_nodes(core.DEFAULT_CHANNEL, 'cache'))
    return manager


def nightly_address(manager, node_id):
    find = getattr(manager, 'get_git_install_url', None) or manager._get_git_install_url
    return asyncio.run(find(node_id, 'nightly', 'default', 'cache'))


@pytest.mark.parametrize('node_id, address', [('comfyui-foo', FOO_URL), ('comfyui-baz', 'https://github.com/example/comfyui-baz')],
                         ids=['of the channel', 'of the registry alone'])
def test_nightly_of_a_nodepack_with_a_repository_is_cloned_from_it(manager, node_id, address):
    assert nightly_address(manager, node_id) == address


@pytest.mark.parametrize('node_id', ['zz-norepo', 'zz-nowhere'], ids=['no repository', 'not listed'])
def test_nightly_of_a_nodepack_without_a_repository_is_not_found(manager, node_id):
    with pytest.raises(LookupError, match=f"Node '{node_id}@nightly' not found in \\[default, cache\\]"):
        nightly_address(manager, node_id)


def test_nightly_install_of_a_nodepack_without_a_repository_fails_and_clones_nothing(manager, custom_nodes):  # noqa: F811
    result = asyncio.run(manager.install_by_id('zz-norepo', 'nightly', 'default', 'cache'))

    assert (result.result, result.msg) == (False, "Node 'zz-norepo@nightly' not found in [default, cache]")
    assert list(custom_nodes.iterdir()) == []
