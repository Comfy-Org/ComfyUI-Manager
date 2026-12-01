import asyncio
from urllib.parse import parse_qs, urlsplit

import pytest

from _install_flags_testutil import import_context, import_reader

REGISTRY_PAGE_CAP = 100


class Registry:
    def __init__(self, count):
        self.nodes = [{'id': f'node-{i:04}', 'latest_version': {'version': '1.0.0'}} for i in range(count)]
        self.requests = []

    async def get(self, uri, **kwargs):
        self.requests.append(uri)
        query = parse_qs(urlsplit(uri).query)
        page = int(query['page'][0])
        limit = min(int(query['limit'][0]), REGISTRY_PAGE_CAP)
        return {'nodes': [dict(x) for x in self.nodes[(page - 1) * limit:page * limit]],
                'page': page, 'limit': limit, 'total': len(self.nodes),
                'totalPages': -(-len(self.nodes) // limit)}


@pytest.fixture
def cnr_utils(monkeypatch, tmp_path):
    import_context()
    core = import_reader('glob')
    from comfyui_manager.common import cnr_utils

    monkeypatch.setattr(cnr_utils.manager_util, 'cache_dir', str(tmp_path))
    monkeypatch.setattr(core, 'get_config', lambda: {'verbose': False})
    monkeypatch.setattr(cnr_utils.time, 'sleep', lambda seconds: None)
    return cnr_utils


def test_full_read_asks_for_the_largest_page_the_registry_gives(cnr_utils, monkeypatch):
    registry = Registry(250)
    monkeypatch.setattr(cnr_utils.manager_util, 'get_data_with_cache', registry.get)

    nodes = asyncio.run(cnr_utils.get_cnr_data(cache_mode=False))

    assert sorted(x['id'] for x in nodes) == [x['id'] for x in registry.nodes]
    assert len(registry.requests) == 3
