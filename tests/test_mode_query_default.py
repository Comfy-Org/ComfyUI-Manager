import asyncio
import json
import re
from types import SimpleNamespace

import pytest
from aiohttp import web

from legacy_html_testutil import PACKAGE, load_functions
from test_default_channel import COMFY_ORG, configure, registry, route, user, write  # noqa: F401

ROUTES = [('glob', 'fetch_customnode_mappings'), ('legacy', 'fetch_customnode_mappings'),
          ('legacy', 'fetch_customnode_list'), ('legacy', 'fetch_externalmodel_list')]


@pytest.mark.parametrize('server,name', ROUTES)
def test_a_request_without_mode_is_answered_as_mode_cache(user, registry, server, name):  # noqa: F811
    configure(user, None, COMFY_ORG)
    write(user, f'{server} start')
    handler = load_functions(PACKAGE / server / 'manager_server.py', {name, 'reservation_key'}, {
        'core': user.cores[server], 'web': web, 'routes': SimpleNamespace(get=route, post=route), 're': re,
        'nodes': SimpleNamespace(NODE_CLASS_MAPPINGS={}), 'populate_markdown': lambda row: None,
        'check_model_installed': lambda listed: None, 'reserved_actions': SimpleNamespace(view=dict)})[name]

    def ask(**query):
        return json.loads(asyncio.run(handler(SimpleNamespace(rel_url=SimpleNamespace(query=query)))).text)

    assert ask() == ask(mode='cache') != ask(mode='local')
