import pytest

from test_default_channel import COMFY_ORG, run

UNLISTED = 'The channel is not allowed. A channel has to be in `channels.list`.'


def needs(mode):
    return ("The channel 'private' is a folder, and a folder is allowed as a channel only with `network_mode = private`. "
            f'The current network_mode is `{mode}`.')


SHARE = '''
share = user / 'share'
share.mkdir()
SHARED_URL = 'https://github.com/example/ComfyUI-Shared'
(share / 'custom-node-list.json').write_text(json.dumps({'custom_nodes': [
    {'author': 'example', 'title': 'ComfyUI-Shared', 'reference': SHARED_URL, 'files': [SHARED_URL], 'install_type': 'git-clone',
     'description': ''}]}))
read, cloned = [], []
read_data = manager_util.get_data

async def recording(uri, silent=False):
    read.append(uri)
    return await read_data(uri, silent)

def repo_install(url, to_path, **kwargs):
    cloned.append(url)
    return core.ManagedResult('install')

manager_util.get_data = recording
core.unified_manager.repo_install = repo_install

def install(channel):
    result = asyncio.run(core.unified_manager.install_by_id('ComfyUI-Shared', 'unknown', channel, 'cache'))
    return [result.result, result.msg]

def of_the_share():
    return sorted(os.path.basename(uri) for uri in read if uri.startswith(str(share)))

def listed():
    handler = server('fetch_customnode_list')['fetch_customnode_list']
    return asyncio.run(handler(SimpleNamespace(rel_url=SimpleNamespace(query={'mode': 'cache'}))))
'''


def test_a_folder_that_channels_list_names_is_a_channel_of_a_private_network():
    data = run(SHARE + f'''
configure(share, {COMFY_ORG!r}, 'network_mode = private')
with open(user / 'channels.list', 'a') as f:
    f.write(f'private::{{share}}\\n')
start()
listed = answer('fetch_customnode_list', mode='cache')
emit({{'listed': [listed['channel'], list(listed['node_packs'])], 'selected': answer('get_channel_url_list')['selected'],
       'installed': install('private'), 'cloned': cloned}})
''')

    assert data == {'listed': ['private', ['ComfyUI-Shared']], 'selected': 'private', 'installed': [True, None],
                    'cloned': ['https://github.com/example/ComfyUI-Shared']}


@pytest.mark.parametrize('channel', ['str(share)', "'\\\\\\\\attacker\\\\share'"], ids=['folder', 'UNC'])
def test_a_request_cannot_name_a_folder_that_channels_list_does_not_have(channel):
    data = run(SHARE + f'''
configure(None, {COMFY_ORG!r}, 'network_mode = private')
start()
read.clear()
channel = {channel}
emit({{'installed': install(channel), 'cloned': cloned, 'read': read}})
''')

    assert data == {'installed': [False, UNLISTED], 'cloned': [], 'read': []}


@pytest.mark.parametrize('lines', [('network_mode = private',), ()], ids=['private', 'public'])
def test_a_folder_that_only_config_ini_names_is_refused(lines):
    data = run(SHARE + f'''
configure(share, {COMFY_ORG!r}, *{lines!r})
start()
response = listed()
emit({{'listed': [response.status, response.text], 'read': of_the_share()}})
''')

    assert data == {'listed': [403, UNLISTED], 'read': []}


@pytest.mark.parametrize('lines,mode', [((), 'public'), (('network_mode = offline',), 'offline')], ids=['public', 'offline'])
def test_a_folder_on_another_network_is_refused_with_the_setting_it_needs(lines, mode):
    data = run(SHARE + f'''
configure(share, {COMFY_ORG!r}, *{lines!r})
with open(user / 'channels.list', 'a') as f:
    f.write(f'private::{{share}}\\n')
start()
response = listed()
emit({{'listed': [response.status, response.text], 'installed': install('private'), 'cloned': cloned, 'read': of_the_share()}})
''')

    assert data == {'listed': [403, needs(mode)], 'installed': [False, needs(mode)], 'cloned': [], 'read': []}


def test_the_start_warns_of_a_folder_on_a_public_network_and_completes():
    data = run(SHARE + f'''
configure(share, {COMFY_ORG!r})
with open(user / 'channels.list', 'a') as f:
    f.write(f'private::{{share}}\\n')
warned = []
logging.getLogger().addHandler(type('Recorder', (logging.Handler,), {{'emit': lambda self, record: warned.append(record.getMessage())}})())
failed = start()
emit({{'failed': failed, 'warned': [message for message in warned if 'network_mode' in message], 'read': of_the_share()}})
''')

    assert data == {'failed': None, 'warned': [f'[ComfyUI-Manager] {needs("public")}'], 'read': []}
