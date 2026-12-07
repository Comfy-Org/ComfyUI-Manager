import pytest

from test_default_channel import COMFY_ORG, run

ROUTES = ['fetch_customnode_list', 'fetch_customnode_mappings', 'fetch_externalmodel_list']


@pytest.mark.parametrize('route', ROUTES)
def test_a_request_without_mode_is_answered_as_mode_cache(route):
    without, cache, local = run(f'''
import re
configure(None, {COMFY_ORG!r})
start()
handler = server({route!r})
handler.update(nodes=SimpleNamespace(NODE_CLASS_MAPPINGS={{}}), re=re, check_model_installed=lambda listed: None)

def ask(**query):
    return json.loads(asyncio.run(handler[{route!r}](SimpleNamespace(rel_url=SimpleNamespace(query=query)))).text)

emit([ask(), ask(mode='cache'), ask(mode='local')])
''')

    assert without == cache != local
