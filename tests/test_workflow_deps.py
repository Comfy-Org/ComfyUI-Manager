import pytest

from test_invalid_installation import run

CM_CLI = '''
import io, typer, rich.console
from typing import Optional
from typing_extensions import Annotated

async def get_data_by_mode(mode, filename, channel_url=None):
    if filename == 'extension-node-map.json':
        return {FOO_URL: [['FooNode'], {}], BAR_URL: [['BarNode'], {}]}
    return {'custom_nodes': [dict(item) for item in NODE_LIST]}

async def auto_save_snapshot():
    pass

core.get_data_by_mode = get_data_by_mode
out = io.StringIO()
cm_cli = {'asyncio': asyncio, 'os': os, 'json': json, 'core': core, 'unified_manager': manager, 'typer': typer,
          'Annotated': Annotated, 'Optional': Optional, 'app': SimpleNamespace(command=lambda *args, **kwargs: lambda f: f),
          'print': rich.console.Console(file=out, width=1000, color_system=None).print,
          'auto_save_snapshot': auto_save_snapshot, 'comfy_path': tmp,
          'manager_util': SimpleNamespace(get_installed_packages=dict,
                                          PIPFixer=lambda *args: SimpleNamespace(fix_broken=lambda: None)),
          'cmd_ctx': SimpleNamespace(set_user_directory=lambda path: None, set_channel_mode=lambda channel, mode: reload(),
                                     mode='cache', channel='default')}
for name in ('enable_node', 'deps_in_workflow', 'install_deps'):
    cm_cli_function(name, cm_cli)
workflow = pathlib.Path(tmp) / 'workflow.json'
workflow.write_text(json.dumps({'nodes': [{'id': 1, 'type': 'FooNode'}, {'id': 2, 'type': 'BarNode'}]}))
deps = pathlib.Path(tmp) / 'deps.json'
'''

FOO_URL = 'https://github.com/example/ComfyUI-Foo'
BAR_URL = 'https://github.com/example/ComfyUI-Bar'


@pytest.mark.parametrize('folder, kwargs, foo, bar', [
    ('comfyui-foo', "'comfyui-foo', tracking=True", 'installed', 'not-installed'),
    ('.disabled/comfyui-foo@1_0_1', "'comfyui-foo', tracking=True", 'disabled', 'not-installed'),
    ('.disabled/comfyui-foo@nightly', 'git_url=FOO_URL', 'disabled', 'not-installed'),
    ('ComfyUI-Bar', 'git_url=BAR_URL', 'not-installed', 'installed'),
    ('.disabled/ComfyUI-Bar', 'git_url=BAR_URL', 'not-installed', 'disabled'),
    ('ComfyUI-Bar.disabled', 'git_url=BAR_URL', 'not-installed', 'disabled'),
], ids=['registry', 'registry-disabled', 'nightly-disabled', 'git', 'git-disabled', 'git-disabled-old-style'])
def test_deps_in_workflow_writes_the_state_of_each_nodepack(folder, kwargs, foo, bar):
    data = run(CM_CLI + f'''
pack({folder!r}, {kwargs})
cm_cli['deps_in_workflow'](workflow=str(workflow), output=str(deps), channel=None, mode=None, user_directory=None)
emit(json.loads(deps.read_text()))
''')

    assert data == {'custom_nodes': {FOO_URL: {'state': foo, 'hash': '-'}, BAR_URL: {'state': bar, 'hash': '-'}},
                    'unknown_nodes': []}


@pytest.mark.parametrize('folder, kwargs, enabled', [
    ('.disabled/comfyui-foo@1_0_1', "'comfyui-foo', tracking=True", 'comfyui-foo'),
    ('.disabled/ComfyUI-Bar', 'git_url=BAR_URL', 'ComfyUI-Bar'),
    ('ComfyUI-Bar.disabled', 'git_url=BAR_URL', 'ComfyUI-Bar'),
], ids=['registry', 'git', 'git-old-style'])
def test_install_deps_enables_a_disabled_nodepack(folder, kwargs, enabled):
    data = run(CM_CLI + f'''
pack({folder!r}, {kwargs})
url = FOO_URL if {enabled!r} == 'comfyui-foo' else BAR_URL
deps.write_text(json.dumps({{'custom_nodes': {{url: {{'state': 'disabled', 'hash': '-'}}}}, 'unknown_nodes': []}}))
cm_cli['install_deps'](deps=str(deps), channel=None, mode=None, user_directory=None)
emit({{'left': listing(), 'out': out.getvalue().splitlines()}})
''')

    assert data['left'] == [enabled]
    assert data['out'][-1] == 'Dependency installation and activation complete.'


INSTALL_MISSING = CM_CLI + """
import git_utils

del manager.execute_install_script
config['always_lazy_install'] = False
cm_cli.update(sys=sys, git_utils=git_utils, show_versions=lambda name: None)
cm_cli['cmd_ctx'].no_deps = False
for name in ('install_node', 'missing_workflow_specs', 'install_missing_workflow_packs'):
    cm_cli_function(name, cm_cli)

FAILS = 'import sys\\nsys.exit(7)\\n'

def registry_serves_foo(install_py=None):
    def download(url, directory, name):
        archive_of_foo(url, directory, name)
        if install_py is not None:
            with zipfile.ZipFile(pathlib.Path(directory) / name, 'a') as archive:
                archive.writestr('install.py', install_py)
    registry_api(download=download)

def git_serves_bar(install_py=None, found=True):
    def clone(url, path, **kwargs):
        if not found:
            raise OSError('repository not found')
        folder = pack(pathlib.Path(path).name, git_url=url)
        if install_py is not None:
            (folder / 'install.py').write_text(install_py)
        return SimpleNamespace(git=SimpleNamespace(clear_cache=lambda: None), close=lambda: None)
    core.git.Repo.clone_from = staticmethod(clone)

def install_missing(option=True, **more):
    code = 0
    try:
        cm_cli['deps_in_workflow'](workflow=str(workflow), output=str(deps), channel=None, mode=None, user_directory=None,
                                   install_missing=option)
    except SystemExit as e:
        code = e.code
    states = {url: nodepack['state'] for url, nodepack in json.loads(deps.read_text())['custom_nodes'].items()}
    emit({'code': code, 'left': listing(), 'out': out.getvalue().splitlines(), 'states': states, **more})
"""

# the registry list is asked of the registry itself, or read from the cache an earlier run left
REGISTRY_LIST_IS_WATCHED = """
asked = []

async def get_cnr_data(cache_mode=True, dont_wait=True):
    asked.append('cache' if cache_mode else 'registry')
    return REGISTRY

cnr_utils.get_cnr_data = get_cnr_data
"""

DEPENDENCIES_FAILED = 'WARN: 1 nodepack(s) are installed, but a step of their install failed: '
NOT_INSTALLED = 'ERROR: could not install 1 nodepack(s): '


@pytest.mark.parametrize('foo, bar, failed', [
    ('FAILS', 'None', 'comfyui-foo'), ('None', 'FAILS', BAR_URL),
], ids=['registry', 'git'])
def test_install_missing_counts_a_nodepack_whose_install_script_failed_as_installed(foo, bar, failed):
    data = run(INSTALL_MISSING + f"""
registry_serves_foo({foo})
git_serves_bar({bar})
install_missing()
""")

    assert data['left'] == ['ComfyUI-Bar', 'comfyui-foo']
    assert data['out'][-1] == DEPENDENCIES_FAILED + str([failed])
    assert not [line for line in data['out'] if line.startswith('ERROR: could not install')]
    assert data['code'] == -2


@pytest.mark.parametrize('setup, left, missing', [
    ('registry_serves_foo(); git_serves_bar(found=False)', ['comfyui-foo'], BAR_URL),
    ('registry_api(download=refused); git_serves_bar()', ['ComfyUI-Bar'], 'comfyui-foo'),
], ids=['git', 'registry'])
def test_install_missing_exits_with_1_for_a_nodepack_that_is_still_not_installed(setup, left, missing):
    data = run(INSTALL_MISSING + f"""
{setup}
install_missing()
""")

    assert data['left'] == left
    assert data['out'][-1] == NOT_INSTALLED + str([missing])
    assert not [line for line in data['out'] if line.startswith('WARN')]
    assert data['code'] == 1


def test_install_missing_tells_failed_dependencies_from_a_nodepack_that_is_not_installed():
    data = run(INSTALL_MISSING + """
registry_serves_foo(FAILS)
git_serves_bar(found=False)
install_missing()
""")

    assert data['left'] == ['comfyui-foo']
    assert data['out'][-2:] == [DEPENDENCIES_FAILED + "['comfyui-foo']", NOT_INSTALLED + str([BAR_URL])]
    assert data['code'] == 1


def test_install_missing_ends_with_0_when_every_nodepack_and_its_dependencies_install():
    data = run(INSTALL_MISSING + """
registry_serves_foo('')
git_serves_bar('')
install_missing()
""")

    assert data['left'] == ['ComfyUI-Bar', 'comfyui-foo']
    assert data['out'][-1].split() == ['[2/2]', '[INSTALLED]', BAR_URL]
    assert data['code'] == 0


def test_install_missing_with_every_nodepack_installed():
    data = run(INSTALL_MISSING + """
pack('comfyui-foo', 'comfyui-foo', tracking=True)
pack('ComfyUI-Bar', git_url=BAR_URL)
install_missing()
""")

    assert data['out'][-1] == 'No missing nodepacks to install.'
    assert data['code'] == 0


def test_install_missing_does_not_install_a_single_file_nodepack():
    url = 'https://github.com/example/nodes/raw/main/single.py'
    data = run(INSTALL_MISSING + f"""
async def get_data_by_mode(mode, filename, channel_url=None):
    if filename == 'extension-node-map.json':
        return {{{url!r}: [['FooNode'], {{}}]}}
    return {{'custom_nodes': []}}

core.get_data_by_mode = get_data_by_mode
install_missing()
""")

    assert data['left'] == []
    assert data['out'][-2:] == [f'SKIP single-file nodepack, install it manually: {url}', NOT_INSTALLED + str([url])]
    assert data['code'] == 1


def test_install_missing_tells_a_failed_clone_when_the_registry_list_arrives_during_the_run():
    data = run(INSTALL_MISSING + """
registry = []

async def get_cnr_data(*args, **kwargs):
    return registry

def install_node(*args, **kwargs):
    registry.extend(REGISTRY)
    return install_node_of_cm_cli(*args, **kwargs)

cnr_utils.get_cnr_data = get_cnr_data
install_node_of_cm_cli, cm_cli['install_node'] = cm_cli['install_node'], install_node
pack('ComfyUI-Bar', git_url=BAR_URL)
git_serves_bar(found=False)
install_missing()
""")

    assert data['left'] == ['ComfyUI-Bar']
    assert data['out'][-1] == NOT_INSTALLED + str([FOO_URL])
    assert not [line for line in data['out'] if line.startswith('WARN')]
    assert data['code'] == 1


# without the option the command writes what it wrote: it does not read the registry list from the cache
@pytest.mark.parametrize('option, foo, left, last', [
    (True, 'installed', ['ComfyUI-Bar', 'comfyui-foo'], ['[1/1]', '[INSTALLED]', BAR_URL]),
    (False, 'not-installed', ['comfyui-foo'], ['Workflow', 'dependencies', 'are', 'being', 'saved', 'into']),
], ids=['with the option', 'without'])
def test_install_missing_leaves_an_installed_registry_nodepack_alone_when_the_registry_does_not_answer(option, foo, left, last):
    data = run(INSTALL_MISSING + f"""
async def get_cnr_data(cache_mode=True, dont_wait=True):
    return REGISTRY if cache_mode else {{}}

cnr_utils.get_cnr_data = get_cnr_data
cm_cli['cmd_ctx'].mode = 'remote'
cm_cli['cmd_ctx'].set_channel_mode = lambda channel, mode: asyncio.run(manager.reload('remote', dont_wait=False))
pack('comfyui-foo', 'comfyui-foo', tracking=True)
git_serves_bar('')
install_missing({option})
""")

    assert data['left'] == left
    assert data['states'] == {FOO_URL: foo, BAR_URL: 'not-installed'}
    assert data['out'][-1].split()[:len(last)] == last
    assert data['code'] == 0


def test_install_missing_reads_the_registry_list_once_when_the_registry_answers():
    data = run(INSTALL_MISSING + REGISTRY_LIST_IS_WATCHED + """
pack('comfyui-foo', 'comfyui-foo', tracking=True)
pack('ComfyUI-Bar', git_url=BAR_URL)
install_missing(asked=asked)
""")

    assert data['out'][-1] == 'No missing nodepacks to install.'
    assert data['asked'] == ['cache']


def test_install_missing_does_not_ask_the_registry_after_a_failed_install():
    data = run(INSTALL_MISSING + REGISTRY_LIST_IS_WATCHED + """
cm_cli['cmd_ctx'].mode = 'remote'
registry_serves_foo(FAILS)
git_serves_bar()
install_missing(asked=asked)
""")

    assert data['code'] == -2
    assert 'registry' not in data['asked']
