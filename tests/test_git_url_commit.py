import pytest

from test_install_flags_config import _run_child

GITLAB = 'gitlab.example.com/grp/ComfyUI-Foo.git'
# (url, the url that is left without the commit, the commit, the url that is cloned)
URLS = [
    ('https://github.com/example/ComfyUI-Foo', 'https://github.com/example/ComfyUI-Foo', '', 'https://github.com/example/ComfyUI-Foo'),
    ('https://github.com/example/ComfyUI-Foo@abc1234', 'https://github.com/example/ComfyUI-Foo', 'abc1234', 'https://github.com/example/ComfyUI-Foo'),
    (f'https://{GITLAB}@feature/x', f'https://{GITLAB}', 'feature/x', f'https://{GITLAB}'),
    ('git@github.com:example/ComfyUI-Foo.git', 'git@github.com:example/ComfyUI-Foo.git', '', 'https://github.com/example/ComfyUI-Foo'),
    ('git@github.com:example/ComfyUI-Foo.git@abc1234', 'git@github.com:example/ComfyUI-Foo.git', 'abc1234', 'https://github.com/example/ComfyUI-Foo'),
    (f'git@{GITLAB.replace("/", ":", 1)}', f'git@{GITLAB.replace("/", ":", 1)}', '', f'git@{GITLAB.replace("/", ":", 1)}'),
    (f'ssh://git@{GITLAB}', f'ssh://git@{GITLAB}', '', f'ssh://git@{GITLAB}'),
    (f'ssh://git@{GITLAB}@v1.0', f'ssh://git@{GITLAB}', 'v1.0', f'ssh://git@{GITLAB}'),
    (f'https://user:token@{GITLAB}', f'https://user:token@{GITLAB}', '', f'https://user:token@{GITLAB}'),
    (f'https://user:token@{GITLAB}@abc1234', f'https://user:token@{GITLAB}', 'abc1234', f'https://user:token@{GITLAB}'),
]

SCRIPT = '''
import asyncio, json, os, pathlib
from unittest.mock import Mock
import cnr_utils
nodes = pathlib.Path(tmp) / 'custom_nodes'
nodes.mkdir()
sys.modules['folder_paths'].get_folder_paths = lambda name: [str(nodes)]
manager_core.get_default_custom_nodes_path = lambda: str(nodes)
manager_core.get_config = lambda: {{'network_mode': 'public', 'channel_url': manager_core.DEFAULT_CHANNEL,
                                    'http_channel_enabled': False}}

async def get_cnr_data(*args, **kwargs):
    return []

async def get_data_by_mode(mode, filename, channel_url=None):
    return {{'custom_nodes': []}}

cnr_utils.get_cnr_data = get_cnr_data
manager_core.get_data_by_mode = get_data_by_mode
manager_core.execute_install_script = Mock(return_value=True)
manager_core.platform.system = lambda: 'Linux'
clones = []

def clone_from(url, path, **options):
    clones.append([url, os.path.basename(path)])
    return Mock()

manager_core.git.Repo.clone_from = clone_from
result = []
for url in {urls!r}:
    clones.clear()
    asyncio.run(manager_core.gitclone_install(url, instant_execution=True))
    result.append([list(manager_core.extract_url_and_commit_id(url)), clones[:]])
print(json.dumps(result))
'''


@pytest.fixture(scope='module')
def installed():
    return _run_child(SCRIPT.format(urls=[url for url, *_ in URLS]))


@pytest.mark.parametrize('index', range(len(URLS)), ids=[url for url, *_ in URLS])
def test_the_user_of_a_git_url_is_not_a_commit(installed, index):
    _, without_commit, commit, cloned = URLS[index]
    split, clones = installed[index]
    assert split == [without_commit, commit]
    assert clones == [[cloned, 'ComfyUI-Foo']]


def test_the_user_of_a_git_url_with_no_path_is_not_a_commit():
    split = _run_child(
        "print(json.dumps(manager_core.extract_url_and_commit_id('https://user:token@git.example.com')))"
    )
    assert split == ['https://user:token@git.example.com', '']
