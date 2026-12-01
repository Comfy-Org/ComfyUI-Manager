from test_install_flags_config import _run_child


def test_full_read_asks_for_the_largest_page_the_registry_gives():
    data = _run_child('''
import asyncio
from urllib.parse import parse_qs, urlsplit
import cnr_utils
import manager_util

manager_util.cache_dir = tmp
cnr_utils.time.sleep = lambda seconds: None
nodes = [{'id': f'node-{i:04}', 'latest_version': {'version': '1.0.0'}} for i in range(250)]
requests = []

async def registry(uri, **kwargs):
    requests.append(uri)
    query = parse_qs(urlsplit(uri).query)
    page = int(query['page'][0])
    # api.comfy.org answers a limit above 100 with pages of 100, and totalPages counts pages of 100
    limit = min(int(query['limit'][0]), 100)
    return {'nodes': [dict(x) for x in nodes[(page - 1) * limit:page * limit]], 'page': page, 'limit': limit,
            'total': len(nodes), 'totalPages': -(-len(nodes) // limit)}

cnr_utils.manager_util.get_data_with_cache = registry
read = asyncio.run(cnr_utils.get_cnr_data(cache_mode=False))
print(json.dumps({'ids': sorted(x['id'] for x in read), 'requests': len(requests)}))
''')

    assert data['ids'] == [f'node-{i:04}' for i in range(250)]
    assert data['requests'] == 3
