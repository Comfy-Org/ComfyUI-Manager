import ast
import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from pydantic import ValidationError

import test_invalid_installation
from _install_flags_testutil import GIT_LOCATION, _import_real
from legacy_html_testutil import PACKAGE, generated_models, load_functions
from test_invalid_installation import (BAR_URL, REGISTRY, block_page, core, custom_nodes, listing,  # noqa: F401 -- fixtures
                                      refused, registry_api, reload, run_glob_worker)
from test_legacy_install_target import NOT_A_VERSION_OF_BAR, REFUSALS, SECURITY_ERROR, levels

GLOB = pytest.mark.parametrize('core', ['glob'], indirect=True)
LEGACY = pytest.mark.parametrize('core', ['legacy'], indirect=True)
LEGACY_SERVER = {'Refusal', 'get_risky_level', '_dedicated_install_allowed', 'is_install_allowed', 'asks_for_an_enable', 'replaces_cnr_with_nightly',
                 '_install_target', '_queue_node_install', 'dependency_changes'}

# uv has no variable that turns its index off: UV_OFFLINE keeps it from every request
NOTHING_IS_FETCHED = {'PIP_NO_INDEX': '1', 'PIP_NO_CACHE_DIR': '1', 'PIP_DISABLE_PIP_VERSION_CHECK': '1',
                      'UV_OFFLINE': '1', 'UV_NO_CACHE': '1'}
FOO = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': '1.0.1'}
LATEST_OF_FOO = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': 'latest'}
NIGHTLY_OF_FOO = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': 'nightly'}
BAR = {'id': 'ComfyUI-Bar', 'version': 'unknown', 'selected_version': 'unknown', 'files': [BAR_URL]}
NOTHING_LEFT = {'in the temporary folder': [], 'in custom_nodes': [], 'scheduled': {}}


def write_wheel(folder, name, version, requires=(), summary='a package of the test'):
    dist = f"{re.sub('[-_.]+', '_', name).lower()}-{version}"
    files = {
        f'{dist}.dist-info/METADATA': f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\nSummary: {summary}\n'
                                      + ''.join(f'Requires-Dist: {requirement}\n' for requirement in requires),
        f'{dist}.dist-info/WHEEL': 'Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n',
    }
    record = f'{dist}.dist-info/RECORD'
    path = folder / f'{dist}-py3-none-any.whl'
    with zipfile.ZipFile(path, 'w') as wheel:
        for member, text in files.items():
            wheel.writestr(member, text)
        wheel.writestr(record, ''.join(f'{member},,\n' for member in [*files, record]))
    return path


BACKEND = '''
import os, pathlib


def built(hook):
    with open(os.environ['DEMO_BUILT'], 'a') as marks:
        marks.write(hook + '\\n')


def get_requires_for_build_wheel(config_settings=None):
    built('get_requires_for_build_wheel')
    return []


def get_requires_for_build_editable(config_settings=None):
    built('get_requires_for_build_editable')
    return []


def prepare_metadata_for_build_wheel(metadata_directory, config_settings=None):
    built('prepare_metadata_for_build_wheel')
    folder = pathlib.Path(metadata_directory) / '%(dist)s.dist-info'
    folder.mkdir()
    (folder / 'METADATA').write_text('Metadata-Version: 2.1\\nName: %(name)s\\nVersion: %(version)s\\n')
    return folder.name
'''


def source_files(name, version, requires=None):
    """The files of a source of a package whose build code says in the file DEMO_BUILT names that it ran.

    Only that code can describe the package, unless `requires` is given: the source then states what it needs.
    """
    dist = f"{re.sub('[-_.]+', '_', name).lower()}-{version}"
    build = '[build-system]\nrequires = []\nbuild-backend = "backend"\nbackend-path = ["."]\n'
    files = {'pyproject.toml': build, 'backend.py': BACKEND % {'dist': dist, 'name': name, 'version': version},
             'PKG-INFO': f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n'}
    if requires is not None:
        files['pyproject.toml'] = build + f'[project]\nname = "{name}"\nversion = "{version}"\ndependencies = {json.dumps(requires)}\n'
        files['PKG-INFO'] = f'Metadata-Version: 2.2\nName: {name}\nVersion: {version}\n' + ''.join(f'Requires-Dist: {requirement}\n' for requirement in requires)
    return dist, files


def write_sdist(folder, name, version, requires=None):
    dist, files = source_files(name, version, requires)
    path = folder / f'{dist}.tar.gz'
    with tarfile.open(path, 'w:gz') as sdist:
        for member, text in files.items():
            (folder / member).write_text(text)
            sdist.add(folder / member, f'{dist}/{member}')
            (folder / member).unlink()
    return path


def write_source(folder, name, version):
    dist, files = source_files(name, version)
    (folder / dist).mkdir()
    for member, text in files.items():
        (folder / dist / member).write_text(text)
    return folder / dist


@pytest.fixture(scope='module')
def wheels(tmp_path_factory):
    folder = tmp_path_factory.mktemp('dependency-changes-wheels')
    for version in ('1.0', '2.0', '3.0'):
        write_wheel(folder, 'demo-a', version)
    for version in ('1.0', '2.0'):
        write_wheel(folder, 'demo-b', version)
    write_wheel(folder, 'demo-c', '1.0', ['demo-a<2'])
    write_wheel(folder, 'demo-d', '1.0', ['demo-a>=3'])
    for version in ('1.0', '2.0'):
        write_wheel(folder, 'Demo.E', version)
    write_wheel(folder, 'demo-e', '0.5')
    write_wheel(folder, 'demo-u', '1.0', summary='노드팩 \N{ROCKET}')
    write_sdist(folder, 'demo-s', '1.0')
    write_wheel(folder, 'demo-t', '1.0', ['demo-s'])
    away = folder / 'away'    # what no index lists
    away.mkdir()
    write_sdist(away, 'demo-w', '1.0', ['demo-a<2'])
    write_wheel(away, 'demo-v', '1.0', [f"demo-s @ {(folder / 'demo_s-1.0.tar.gz').as_uri()}"])
    shutil.copytree(write_source(away, 'demo-x', '1.0'), away / 'demo x')
    return folder


def environment(tmp_path_factory, wheels, name, create, base):
    root = tmp_path_factory.mktemp(f'dependency-changes-{name}')
    python = str(root / 'env' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python'))
    variables = {**NOTHING_IS_FETCHED, 'PIP_FIND_LINKS': str(wheels), 'UV_FIND_LINKS': str(wheels), 'UV_PYTHON': python}
    if subprocess.run([*create, str(root / 'env')], capture_output=True, env={**os.environ, **variables}).returncode != 0:
        pytest.skip(f'no environment of {name} for this interpreter')
    base = [python if part is None else part for part in base]
    done = subprocess.run([*base, 'install', 'demo-a==2.0', 'Demo.E==1.0'], capture_output=True, text=True, env={**os.environ, **variables})
    assert done.returncode == 0, done.stdout + done.stderr
    return SimpleNamespace(name=name, base=base, variables=variables, wheels=wheels)


PIP = [sys.executable, '-m', 'venv'], [None, '-m', 'pip']


@pytest.fixture(scope='module')
def pip(tmp_path_factory, wheels):
    return environment(tmp_path_factory, wheels, 'pip', *PIP)


@pytest.fixture
def pip_of_one_test(tmp_path_factory, wheels):
    return environment(tmp_path_factory, wheels, 'pip', *PIP)


@pytest.fixture(scope='module')
def uv(tmp_path_factory, wheels):
    return environment(tmp_path_factory, wheels, 'uv', [sys.executable, '-m', 'uv', 'venv', '--python', sys.executable],
                       [sys.executable, '-m', 'uv', 'pip'])


@pytest.fixture(params=['pip', 'uv'])
def installer(request):
    return request.getfixturevalue(request.param)


def archive_with(requirements, files=(), texts=None):
    def download(url, directory, name):
        with zipfile.ZipFile(Path(directory) / name, 'w') as archive:
            archive.writestr('__init__.py', 'NODE_CLASS_MAPPINGS = {}\n')
            if requirements is not None:
                archive.writestr('requirements.txt', requirements)
            for path in files:
                archive.write(path, 'wheels/' + Path(path).name)
            for member, text in (texts or {}).items():
                archive.writestr(member, text)
    return download


class Manager:
    def __init__(self, core, custom_nodes, monkeypatch, tmp_path):  # noqa: F811
        self.core, self.custom_nodes, self.monkeypatch = core, custom_nodes, monkeypatch
        self.reserved_actions = _import_real('comfyui_manager.common.reserved_actions')
        self.temporary, self.origins = tmp_path / 'temporary', tmp_path / 'origins'
        self.temporary.mkdir()
        monkeypatch.setattr(tempfile, 'tempdir', str(self.temporary))
        for name, value in (('pip_blacklist', set()), ('pip_downgrade_blacklist', []), ('pip_overrides', {})):
            monkeypatch.setattr(core.cm_global, name, value, raising=False)
        core.get_config()['allow_git_url_install'] = True
        self.built = tmp_path / 'built'
        monkeypatch.setenv('DEMO_BUILT', str(self.built))
        monkeypatch.setattr(core.manager_util, 'use_unified_resolver', False)
        monkeypatch.setattr(core.manager_util, 'unified_resolver_configured', False)
        monkeypatch.setattr(core.manager_util, 'pip_map', None)
        monkeypatch.setattr(core.manager_util, 'make_pip_cmd', Mock(side_effect=AssertionError('an installer was run')))
        for name in GIT_LOCATION:
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(tmp_path / 'gitconfig'))
        (tmp_path / 'gitconfig').write_text(
            f'[url "{self.origins.as_uri()}/"]\n\tinsteadOf = https://github.com/example/\n[user]\n\tname = t\n\temail = t@example.invalid\n'
            '[protocol "file"]\n\tallow = always\n', encoding='utf-8')

    def use(self, installer):
        for name, value in installer.variables.items():
            self.monkeypatch.setenv(name, value)
        self.monkeypatch.setattr(self.core.manager_util, 'make_pip_cmd', lambda cmd: installer.base + cmd)

    def registry(self, **options):
        registry_api(self.monkeypatch, self.core, **options)

    def origin(self, name, requirements=None, submodule=None, link=None, pinned='1' * 40):
        path = self.origins / name
        path.mkdir(parents=True)
        if link is None:
            (path / 'requirements.txt').write_text(requirements)
        else:
            os.symlink(link, path / 'requirements.txt')
            if requirements is not None:
                (path / link).write_text(requirements)
        commands = [['init', '-q', '-b', 'main'], ['add', '.']]
        if submodule is not None:
            (path / '.gitmodules').write_text(f'[submodule "sub"]\n\tpath = sub\n\turl = {submodule}\n')
            commands += [['add', '.gitmodules'], ['update-index', '--add', '--cacheinfo', f'160000,{pinned},sub']]
        for command in [*commands, ['commit', '-q', '-m', 'a commit']]:
            subprocess.run(['git', *command], cwd=path, check=True)
        return path

    def legacy_server(self, allowed_levels):
        path = PACKAGE / 'legacy/manager_server.py'
        namespace = {
            'core': self.core, 'asyncio': asyncio, 'logging': logging, 'web': web, 'routes': web.RouteTableDef(), 'temp_queue_batch': [],
            'manager_security': self.core.manager_security, 'reserved_actions': self.reserved_actions, 'args': SimpleNamespace(listen='127.0.0.1'),
            'is_allowed_security_level': levels(*allowed_levels),
            'SECURITY_MESSAGE_MIDDLE': 'middle', 'SECURITY_MESSAGE_MIDDLE_P': 'middle+', 'SECURITY_MESSAGE_GENERAL': '',
            'SECURITY_MESSAGE_FLAG_GIT_URL': '{listen} {network_mode}',
        }
        nodes = [node for node in ast.parse(path.read_text(encoding='utf-8')).body if getattr(node, 'name', None) in LEGACY_SERVER]
        assert {node.name for node in nodes} == LEGACY_SERVER
        exec(compile(ast.Module(nodes, []), str(path), 'exec'), namespace)
        return namespace

    def ask(self, params, content_type='application/json', allowed_levels=('middle', 'middle+')):
        if self.core.__name__.endswith('.legacy.manager_core'):
            routes = self.legacy_server(allowed_levels)['routes']
            params = {'ui_id': 'the row', 'pip': [], **params}
        else:
            models = generated_models(self.monkeypatch)
            routes = web.RouteTableDef()
            load_functions(PACKAGE / 'glob/manager_server.py', {'_install_target', 'dependency_changes'}, {
                'core': self.core, 'asyncio': asyncio, 'logging': logging, 'json': json, 'web': web, 'ValidationError': ValidationError, 'routes': routes,
                'manager_security': self.core.manager_security, 'reserved_actions': self.reserved_actions,
                'InstallPackParams': models.InstallPackParams, 'OperationResult': models.OperationResult,
                'security_utils': SimpleNamespace(reject_non_json_post=self.core.manager_security.reject_non_json_post,
                                                  is_allowed_security_level=lambda level: level in allowed_levels),
                'SECURITY_MESSAGE_MIDDLE': 'middle', 'SECURITY_MESSAGE_MIDDLE_P': 'middle+',
            })
        body = params if isinstance(params, bytes) else json.dumps({'mode': 'cache', 'channel': 'default', **params}).encode()
        reload(self.core)

        async def post():
            app = web.Application()
            app.add_routes(routes)
            async with TestClient(TestServer(app)) as client:
                async with client.post('/v2/customnode/dependency_changes', data=body, headers={'Content-Type': content_type}) as response:
                    return response.status, await (response.json() if response.status == 200 else response.text())

        return asyncio.run(post())

    def queue(self, row, allowed_levels=('middle', 'middle+')):
        server = self.legacy_server(allowed_levels)
        reload(self.core)
        answer = asyncio.run(server['_queue_node_install']({'mode': 'cache', 'channel': 'default', 'ui_id': 'the row', 'pip': [], **row}, 'install'))
        return (answer.status, answer.text), server['temp_queue_batch']

    def install(self, params, allowed_levels=('middle', 'middle+')):
        task = generated_models(self.monkeypatch).QueueTaskItem.model_validate({
            'ui_id': 'ui', 'client_id': 'client', 'kind': 'install', 'params': {'mode': 'cache', 'channel': 'default', **params}})
        [(_, message, _)] = run_glob_worker(self.monkeypatch, self.core, task, allowed_levels=allowed_levels)
        return message

    def left(self):
        return {'in the temporary folder': sorted(os.listdir(self.temporary)), 'in custom_nodes': listing(self.custom_nodes),
                'scheduled': self.reserved_actions.view()}


@pytest.fixture
def manager(core, custom_nodes, monkeypatch, tmp_path):  # noqa: F811
    return Manager(core, custom_nodes, monkeypatch, tmp_path)


def check_of_foo(manager, installer, requirements, files=()):
    manager.use(installer)
    manager.registry(download=archive_with(requirements, files))
    return manager.ask(FOO)


def changes(*rows):
    return 200, {'changes': [{'name': name, 'installed': installed, 'version': version, 'downgrade': downgrade}
                             for name, installed, version, downgrade in rows], 'not_checked': []}


def lines_not_checked(answer):
    status, answer = answer
    return [line['requirement'] for line in answer['not_checked']], (status, {**answer, 'not_checked': []})


def test_a_requirement_below_the_installed_version_is_a_change_that_is_a_downgrade(manager, installer):
    assert check_of_foo(manager, installer, 'demo-a<2\n') == changes(('demo-a', '2.0', '1.0', True))


def test_a_requirement_above_the_installed_version_is_a_change_that_is_no_downgrade(manager, installer):
    assert check_of_foo(manager, installer, 'demo-a>2\n') == changes(('demo-a', '2.0', '3.0', False))


def test_a_package_that_is_only_added_is_not_listed(manager, installer):
    assert check_of_foo(manager, installer, 'demo-b\n') == changes()


def test_what_an_added_package_needs_is_a_change(manager, installer):
    assert check_of_foo(manager, installer, 'demo-c\n') == changes(('demo-a', '2.0', '1.0', True))


def installed_later(manager, installer, requirement):
    """The process lists the installed packages, and then an `install.py` or a terminal installs one."""
    manager.use(installer)
    manager.core.manager_util.get_installed_packages()
    subprocess.run(manager.core.manager_util.make_pip_cmd(['install', requirement]), check=True, capture_output=True)


def test_a_package_whose_version_changed_after_the_packages_were_first_listed_is_compared_with_the_version_installed_now(manager, pip_of_one_test):
    installed_later(manager, pip_of_one_test, 'demo-a==1.0')

    assert check_of_foo(manager, pip_of_one_test, 'demo-a>2\n') == changes(('demo-a', '1.0', '3.0', False))


def test_a_package_that_was_installed_after_the_packages_were_first_listed_is_a_change(manager, pip_of_one_test):
    installed_later(manager, pip_of_one_test, 'demo-b==1.0')

    assert check_of_foo(manager, pip_of_one_test, 'demo-b>1\n') == changes(('demo-b', '1.0', '2.0', False))


def test_installed_packages_that_cannot_be_listed_are_an_error_of_the_server_and_not_an_empty_list(manager, installer):
    manager.registry(download=archive_with('demo-a<2\n'))
    manager.monkeypatch.setattr(manager.core.manager_util, 'make_pip_cmd',
                                lambda cmd: installer.base + (['no-such-command'] if cmd == ['list'] else cmd))
    for name, value in installer.variables.items():
        manager.monkeypatch.setenv(name, value)

    assert manager.ask(FOO)[0] == 500


@pytest.mark.parametrize('requirements', ['demo-a>=2\n', '# a comment\n\n', None],
                         ids=['a requirement that is met', 'no requirement', 'no requirements.txt'])
def test_an_install_that_changes_no_installed_package_gives_an_empty_list(manager, installer, requirements):
    assert check_of_foo(manager, installer, requirements) == changes()


def test_the_changes_are_sorted_by_name_whatever_its_spelling(manager, installer):
    """pip names a package as its project does and uv in its normalized form; the line names it in a third way."""
    name = {'pip': 'Demo.E', 'uv': 'demo-e'}[installer.name]

    assert check_of_foo(manager, installer, 'demo_e>1\ndemo-a<2\n') == changes(('demo-a', '2.0', '1.0', True), (name, '1.0', '2.0', False))


@pytest.mark.parametrize('requirements, change', [('demo-c\ndemo-d\n', ('demo-a', '2.0', '3.0', False)), ('demo-d\ndemo-c\n', ('demo-a', '2.0', '1.0', True))],
                         ids=['the upgrade last', 'the downgrade last'])
def test_lines_that_cannot_be_met_together_are_checked_one_at_a_time_and_the_later_line_decides(manager, installer, requirements, change):
    assert check_of_foo(manager, installer, requirements) == changes(change)


def test_a_package_that_two_lines_install_under_two_spellings_of_its_name_is_one_change(manager, installer):
    """pip names a package as the version that it would install spells it."""
    name = {'pip': 'Demo.E', 'uv': 'demo-e'}[installer.name]

    assert check_of_foo(manager, installer, 'demo_e<1\ndemo_e>1\n') == changes((name, '1.0', '2.0', False))


def test_an_index_of_a_line_is_not_asked_for_the_package_of_another_line(manager, uv, tmp_path):
    (tmp_path / 'default').mkdir()
    (tmp_path / 'extra' / 'demo-e').mkdir(parents=True)
    wheel = write_wheel(tmp_path / 'extra' / 'demo-e', 'Demo.E', '3.0')
    (tmp_path / 'extra' / 'demo-e' / 'index.html').write_text(f'<a href="{wheel.name}">{wheel.name}</a>')
    manager.use(uv)
    manager.monkeypatch.setenv('UV_DEFAULT_INDEX', (tmp_path / 'default').as_uri())
    manager.registry(download=archive_with(f"demo-a<2 --extra-index-url {(tmp_path / 'extra').as_uri()}\ndemo_e>1\n"))

    assert manager.ask(FOO) == changes(('demo-a', '2.0', '1.0', True), ('demo-e', '1.0', '2.0', False))


def test_a_line_that_the_installer_cannot_resolve_is_listed_with_its_error_and_the_other_lines_are_checked(manager, installer):
    status, answer = check_of_foo(manager, installer, 'demo-a>5\ndemo-a<2\n')

    assert (status, answer['changes']) == (200, changes(('demo-a', '2.0', '1.0', True))[1]['changes'])
    assert [line['requirement'] for line in answer['not_checked']] == ['demo-a>5']
    assert {'pip': 'ERROR: No matching distribution found for demo-a>5',
            'uv': 'No solution found when resolving dependencies'}[installer.name] in answer['not_checked'][0]['reason']


@pytest.mark.parametrize('listed', [('pip_blacklist', {'Demo_A'}), ('pip_downgrade_blacklist', ['Demo_A'])],
                         ids=['pip_blacklist', 'downgrade_blacklist'])
def test_a_line_that_the_install_skips_for_a_blacklist_is_left_out(manager, installer, listed):
    manager.monkeypatch.setattr(manager.core.cm_global, *listed)

    assert check_of_foo(manager, installer, 'demo-a<2\ndemo_e>1\n') == changes(
        ({'pip': 'Demo.E', 'uv': 'demo-e'}[installer.name], '1.0', '2.0', False))


def away(installer, name):
    return (installer.wheels / 'away' / name).as_uri()


NOT_BUILT = {'a package of an index that has no wheel': lambda installer: 'demo-s',
             'a package that needs one that has no wheel': lambda installer: 'demo-t',
             'a source that the line names by its address': lambda installer: (installer.wheels / 'demo_s-1.0.tar.gz').as_uri(),
             'a source of the nodepack': lambda installer: './wheels/demo_s-1.0.tar.gz',
             'a wheel that names a source by its address': lambda installer: away(installer, 'demo_v-1.0-py3-none-any.whl')}


@pytest.mark.parametrize('line', NOT_BUILT.values(), ids=NOT_BUILT)
def test_a_line_that_only_a_build_can_tell_the_packages_of_is_listed_as_not_checked_and_nothing_of_it_is_run(manager, installer, line):
    answer = check_of_foo(manager, installer, f'{line(installer)}\ndemo-a<2\n', files=[installer.wheels / 'demo_s-1.0.tar.gz'])

    assert lines_not_checked(answer) == ([line(installer)], changes(('demo-a', '2.0', '1.0', True)))
    assert not manager.built.exists()


def test_a_line_that_the_installer_fails_for_says_that_it_was_asked_without_a_build(manager, installer):
    _, answer = check_of_foo(manager, installer, 'demo-s\n')
    reason = answer['not_checked'][0]['reason']

    assert 'asked for wheels alone' in reason
    assert reason.startswith({'pip': 'ERROR: ', 'uv': '  \N{MULTIPLICATION SIGN} No solution found'}[installer.name]), reason


EDITABLE = {'-e and a folder': ('-e {}', 'demo_x-1.0'), 'the long option': ('--editable={}', 'demo_x-1.0'), 'a folder with a space in its name': ('-e {}', 'demo x')}


@pytest.mark.parametrize('line, folder', EDITABLE.values(), ids=EDITABLE)
def test_an_editable_is_listed_as_not_checked_and_nothing_of_it_is_run(manager, installer, line, folder):
    line = line.format(installer.wheels / 'away' / folder)
    status, answer = check_of_foo(manager, installer, f'{line}\ndemo-a<2\n')

    assert (status, answer['changes']) == (200, changes(('demo-a', '2.0', '1.0', True))[1]['changes'])
    assert [str(installer.wheels / 'away' / folder) in line['requirement'] and 'editable' in line['reason'] for line in answer['not_checked']] == [True]
    assert not manager.built.exists()


STATES_WHAT_IT_NEEDS = '[project]\nname = "demo-n"\nversion = "1.0"\ndependencies = ["demo-a<2"]\n'


def test_no_line_reaches_the_copy_of_the_nodepack_from_the_folder_of_the_installer(manager, uv):
    manager.use(uv)
    manager.registry(download=archive_with('../nodepack\n', texts={'pyproject.toml': STATES_WHAT_IT_NEEDS}))

    assert lines_not_checked(manager.ask(FOO)) == (['../nodepack'], changes())


UV_SETTINGS = {'uv.toml': {'uv.toml': '[pip]\nupgrade = true\n'},
               'pyproject.toml': {'pyproject.toml': '[tool.uv.pip]\nupgrade = true\n'},
               'a pyproject.toml that uv cannot read': {'pyproject.toml': '[tool.uv\n'},
               'a pyproject.toml that is no file': {'pyproject.toml/a-file': ''}}


@pytest.mark.parametrize('settings', UV_SETTINGS.values(), ids=UV_SETTINGS)
def test_a_nodepack_with_settings_for_uv_which_the_install_reads_is_not_checked_with_uv(manager, installer, settings):
    manager.use(installer)
    manager.registry(download=archive_with('demo-a\ndemo_e>1\n', texts=settings))
    status, answer = manager.ask(FOO)

    assert lines_not_checked((status, answer)) == {
        'uv': (['demo-a', 'demo_e>1'], changes()), 'pip': ([], changes(('Demo.E', '1.0', '2.0', False)))}[installer.name]
    assert all('uv' in line['reason'] for line in answer['not_checked'])


def test_a_pyproject_without_settings_for_uv_does_not_keep_uv_from_the_check(manager, uv):
    manager.use(uv)
    manager.registry(download=archive_with('demo-a<2\n', texts={'pyproject.toml': '[project]\nname = "comfyui-foo"\nversion = "1.0.1"\n[tool.comfy]\nPublisherId = "x"\n'}))

    assert manager.ask(FOO) == changes(('demo-a', '2.0', '1.0', True))


def test_uv_reads_the_settings_of_the_folders_above_the_nodepack_as_the_install_does(manager, uv):
    (manager.custom_nodes / 'uv.toml').write_text('[pip]\nupgrade = true\n')

    assert check_of_foo(manager, uv, 'demo-a\n') == changes(('demo-a', '2.0', '3.0', False))


@pytest.mark.parametrize('line', ['demo-a\x00<2', 'demo-a<2' + ' ' * 140000 + ';python_version>"3"'], ids=['a NUL character', 'longer than an argument can be'])
def test_a_line_that_no_command_takes_is_listed_as_not_checked_and_the_other_lines_are_checked(manager, installer, line):
    assert lines_not_checked(check_of_foo(manager, installer, f'{line}\ndemo_e>1\n')) == (
        [line], changes(({'pip': 'Demo.E', 'uv': 'demo-e'}[installer.name], '1.0', '2.0', False)))


def test_a_line_that_names_a_file_of_the_nodepack_says_that_the_installer_does_not_get_it(manager, installer):
    wheel = installer.wheels / 'demo_a-1.0-py3-none-any.whl'
    manager.use(installer)
    lines = [f'./wheels/{wheel.name}', wheel.name, './wheels', 'demo-b --extra-index-url wheels']
    manager.registry(download=archive_with(''.join(f'{line}\n' for line in lines), files=[wheel], texts={wheel.name: wheel.read_bytes()}))
    status, answer = manager.ask(FOO)

    assert lines_not_checked((status, answer)) == (lines, changes())
    assert all('of the nodepack' in line['reason'] for line in answer['not_checked']), answer


READ_BY_UV = {'a wheel': ('demo_a-1.0-py3-none-any.whl', None, False), 'a source that states what it needs': ('demo_w-1.0.tar.gz', '1.0', True)}


@pytest.mark.parametrize('file, version, downgrade', READ_BY_UV.values(), ids=READ_BY_UV)
def test_uv_reads_what_a_line_names_by_its_address_and_builds_nothing(manager, uv, file, version, downgrade):
    address = (uv.wheels / file).as_uri() if file.endswith('.whl') else away(uv, file)

    assert check_of_foo(manager, uv, f'{address}\n') == changes(('demo-a', '2.0', version, downgrade))
    assert not manager.built.exists()


def test_pip_is_not_asked_for_what_a_line_names_by_its_address(manager, pip):
    address = (pip.wheels / 'demo_a-1.0-py3-none-any.whl').as_uri()
    status, answer = check_of_foo(manager, pip, f'{address}\ndemo_e>1\n')

    assert lines_not_checked((status, answer)) == ([address], changes(('Demo.E', '1.0', '2.0', False)))
    assert 'pip' in answer['not_checked'][0]['reason']


@pytest.mark.parametrize('line, asked', [
    ('a', True), ('a[extra]>=1,<2 ; python_version > "3"', True), ('A.b_c-d==1.0', True), ('a~=1.0', True),
    ('./folder', False), ('.', False), ('folder/', False), ('./a-1.0-py3-none-any.whl', False), ('./a-1.0-py3-none-any.WHL', False),
    ('./a.whl?/../src', False), ('./a.whl#/../src', False), ('a==1/../src', False), ('a===1/../src', False), ('a (1)/../src', False),
    ('a==1/b', False), ('a~/b', False), ('a\\b', False), ('C:\\a', False),
    ('git+https://github.com/example/a', False), ('a @ git+https://github.com/example/a@v1', False),
    ('https://example.invalid/a-1.0-py3-none-any.whl', False), ('a @ https://example.invalid/a-1.0-py3-none-any.whl', False),
    ('a @ file:///folder/a-1.0-py3-none-any.WHL', False), ('a@file:///folder', False),
    ('-e ./folder', False), ('-e git+https://github.com/example/a', False), ('a --extra-index-url https://example.invalid/simple', False),
])
def test_pip_is_asked_for_a_line_that_names_a_package_and_nothing_by_a_path_an_address_or_an_index(core, line, asked):  # noqa: F811
    manager_util = core.manager_util

    assert manager_util.names_a_package_alone(manager_util.pip_install_args(line, {})) is asked


@pytest.mark.parametrize('line, named', [
    ('./wheels/a-1.0-py3-none-any.whl', True), ('wheels/a-1.0-py3-none-any.whl', True), ('a-1.0.zip', True), ('./wheels', True), ('wheels/', True), ('.', True),
    ('./wheels/a-1.0-py3-none-any.whl[extra] ; python_version > "3"', True), ('-e ./wheels', True),
    ('a --extra-index-url wheels', True), ('a --index-url ./wheels', True), ('a --extra-index-url https://example.invalid/wheels', False),
    ('wheels', False), ('a', False), ('a>=1', False), ('./gone', False), ('../nodepack/a-1.0.zip', False), ('..', False), ('{folder}', False), ('{folder}/a-1.0.zip', False),
    ('git+https://github.com/example/a', False), ('https://example.invalid/a-1.0.zip', False),
])
def test_a_line_names_a_file_of_the_nodepack_when_an_installer_in_its_folder_would_take_it_from_there(core, tmp_path, line, named):  # noqa: F811
    folder = tmp_path / 'nodepack'
    (folder / 'wheels').mkdir(parents=True)
    for name in ('a-1.0.zip', 'wheels/a-1.0-py3-none-any.whl'):
        (folder / name).touch()
    manager_util = core.manager_util

    assert manager_util.names_a_file_of(manager_util.pip_install_args(line.format(folder=folder), {}), str(folder)) is named


THE_INSTALLER = "import os\nopen(os.environ['DEMO_BUILT'], 'a').write('a file of the nodepack ran\\n')\n"


def test_the_installer_is_run_where_no_file_of_the_nodepack_is(manager, installer):
    manager.use(installer)
    manager.registry(download=archive_with('demo-a<2\n', texts={'pip.py': THE_INSTALLER, 'uv.py': THE_INSTALLER}))

    assert manager.ask(FOO) == changes(('demo-a', '2.0', '1.0', True))
    assert not manager.built.exists()


def test_every_line_of_a_switch_from_another_registry_version_is_checked(manager, installer):
    """The start that carries an install out runs every line, also that of a package that is installed."""
    test_invalid_installation.pack(manager.custom_nodes / 'comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)

    assert check_of_foo(manager, installer, 'demo-a<2\ndemo_e>1\n') == changes(
        ('demo-a', '2.0', '1.0', True), ({'pip': 'Demo.E', 'uv': 'demo-e'}[installer.name], '1.0', '2.0', False))


def test_a_line_that_the_server_has_run_in_this_session_is_checked_as_the_start_runs_it_in_a_process_of_its_own(manager, installer):
    manager.core.unified_manager.processed_install.add('demo-a<2')

    assert check_of_foo(manager, installer, 'demo-a<2\n') == changes(('demo-a', '2.0', '1.0', True))


def test_an_install_that_skips_the_post_install_runs_no_pip_and_nothing_is_fetched_to_check_it(manager):
    manager.registry(download=archive_with('demo-a<2\n'))

    assert manager.ask({**FOO, 'skip_post_install': True}) == changes()
    assert manager.core.manager_downloader.download_url.call_count == 0


def another_version_is_disabled(manager):
    test_invalid_installation.pack(manager.custom_nodes / '.disabled/comfyui-foo@1_0_0', 'comfyui-foo', '1.0.0', True, None)


def the_nightly_is_disabled(manager):
    test_invalid_installation.pack(manager.custom_nodes / '.disabled/comfyui-foo@nightly', 'comfyui-foo', '1.0.1', False, 'https://github.com/example/ComfyUI-Foo')


NO_VERSION = {'id': 'comfyui-foo', 'version': '1.0.1', 'skip_post_install': True}
SKIPS = {
    'another version of a nodepack that is disabled, which the install route enables': (
        another_version_is_disabled, {**FOO, 'skip_post_install': True}, ['enable'], (200, {'changes': [], 'not_checked': []})),
    'no version of a nodepack that is disabled, which the install route enables': (
        another_version_is_disabled, NO_VERSION, ['enable'], (200, {'changes': [], 'not_checked': []})),
    'no version of a nodepack that is not disabled, which the install route refuses': (
        lambda manager: None, NO_VERSION, [], (400, 'Specified inactive node not exists: comfyui-foo')),
    'a version that the registry does not have, which the queue fails without scheduling it': (
        lambda manager: None, {**FOO, 'skip_post_install': True}, ['install'], (400, 'not available node: comfyui-foo@1.0.1')),
    'the nightly of a nodepack whose nightly is disabled, which the install route enables': (
        the_nightly_is_disabled, {**NIGHTLY_OF_FOO, 'skip_post_install': True}, ['enable'], (200, {'changes': [], 'not_checked': []})),
    'a registry version that is selected as unknown, which the install route refuses': (
        another_version_is_disabled, {**FOO, 'selected_version': 'unknown', 'skip_post_install': True}, [], (400, 'Invalid installation request')),
    'no version of a nodepack of a channel, which the install route queues as an install': (
        lambda manager: None, {**BAR, 'selected_version': None, 'skip_post_install': True}, ['install'], (200, {'changes': [], 'not_checked': []})),
}


@LEGACY
@pytest.mark.parametrize('prepare, row, queued, answer', SKIPS.values(), ids=SKIPS)
def test_a_row_that_skips_the_post_install_is_answered_as_the_install_route_and_the_queue_take_it(manager, prepare, row, queued, answer):
    """The registry has no such version: the install route asks it nothing for a nodepack that is disabled, and queues its enable."""
    manager.registry(download=archive_with('demo-a<2\n'))
    prepare(manager)
    a_version_that_the_registry_does_not_have(manager)

    assert [kind for kind, item in manager.queue(row)[1]] == queued
    assert manager.ask(row) == answer


@LEGACY
def test_an_enable_that_the_legacy_worker_holds_to_a_higher_level_is_refused_as_by_the_level(manager):
    """The enable of a nightly that is disabled takes the place of the registry version that is enabled."""
    test_invalid_installation.pack(manager.custom_nodes / 'comfyui-foo', 'comfyui-foo', '1.0.1', True, None)
    test_invalid_installation.pack(manager.custom_nodes / '.disabled/comfyui-foo@nightly', 'comfyui-foo', '1.0.1', False, 'https://github.com/example/ComfyUI-Foo')
    manager.registry()

    assert manager.queue(NO_VERSION, ('middle',))[0] == (200, None)
    assert manager.ask(NO_VERSION, allowed_levels=('middle',)) == (403, SECURITY_ERROR)
    assert manager.ask(NO_VERSION) == changes()


@LEGACY
def test_an_enable_that_replaces_no_registry_version_is_checked_at_the_level_of_an_install(manager):
    another_version_is_disabled(manager)
    manager.registry()

    assert manager.ask(NO_VERSION, allowed_levels=('middle',)) == changes()


HERE = {'the version, disabled': (('.disabled/comfyui-foo@1_0_1', 'comfyui-foo', '1.0.1', True, None), FOO),
        'the version, enabled': (('comfyui-foo', 'comfyui-foo', '1.0.1', True, None), FOO),
        'the nightly, disabled': (('.disabled/comfyui-foo@nightly', 'comfyui-foo', '1.0.1', False, 'https://github.com/example/ComfyUI-Foo'), NIGHTLY_OF_FOO),
        'the unknown nodepack, disabled': (('.disabled/ComfyUI-Bar', None, '1.0.1', False, BAR_URL), BAR)}


@pytest.mark.parametrize('here, asked', HERE.values(), ids=HERE)
def test_an_install_of_what_is_in_custom_nodes_runs_no_pip_and_nothing_is_fetched_to_check_it(manager, here, asked):
    folder, *files = here
    test_invalid_installation.pack(manager.custom_nodes / folder, *files)
    manager.registry(download=archive_with('demo-a<2\n'))
    manager.monkeypatch.setattr(manager.core, 'clone_last_commit', Mock())

    assert manager.ask(asked) == changes()
    assert (manager.core.manager_downloader.download_url.call_count, manager.core.clone_last_commit.call_count) == (0, 0)


def test_a_line_that_pip_overrides_replaces_is_checked_as_replaced(manager, installer):
    manager.monkeypatch.setattr(manager.core.cm_global, 'pip_overrides', {'demo-a<2': 'demo-a>2'})

    assert check_of_foo(manager, installer, 'demo-a<2\n') == changes(('demo-a', '2.0', '3.0', False))


@pytest.mark.parametrize('installed, version, downgrade', [
    ('1.10', '1.9', True), ('1.9', '1.10', False), ('2.0', '2.0rc1', True), ('2.0rc1', '2.0', False), ('1.0', '1.0.post1', False),
    ('2.0', None, False), ('2.0', 'main-2024', False), ('custom', '1.0', False),
], ids=['a lower version of two digits', 'a higher version of two digits', 'a release candidate of the installed version',
        'the release of the installed candidate', 'a post release', 'a version that is not known', 'a version that is not one',
        'an installed version that is not one'])
def test_a_change_is_a_downgrade_when_its_version_is_lower_as_python_packages_order_versions(core, installed, version, downgrade):  # noqa: F811
    assert core.manager_util.version_changes({'demo': version}, {'demo': installed}) == [
        {'name': 'demo', 'installed': installed, 'version': version, 'downgrade': downgrade}]


def test_a_package_that_the_code_page_cannot_describe_is_checked(manager, installer):
    """A report on the stdout of pip has the description of every package, and that stdout is in the code page on Windows."""
    manager.monkeypatch.setenv('PYTHONIOENCODING', 'cp1252')

    assert check_of_foo(manager, installer, 'demo-u\ndemo-a<2\n') == changes(('demo-a', '2.0', '1.0', True))


@pytest.fixture
def forced_colours(monkeypatch):
    monkeypatch.setenv('FORCE_COLOR', '1')
    monkeypatch.setenv('CLICOLOR_FORCE', '1')


def test_colours_that_the_environment_forces_do_not_change_the_answer(manager, installer, forced_colours):
    """With them a report on the stdout of pip is not JSON, and a line of uv does not start with ` + name`."""
    assert check_of_foo(manager, installer, 'demo-a<2\n') == changes(('demo-a', '2.0', '1.0', True))


def test_the_error_of_the_installer_has_no_colour_codes_that_the_environment_forces(manager, installer, forced_colours):
    _, answer = check_of_foo(manager, installer, 'demo-a>5\n')
    reason = answer['not_checked'][0]['reason']

    assert 'demo-a' in reason and '\x1b' not in reason


def test_the_latest_version_is_checked_as_the_version_the_registry_list_has(manager):
    manager.registry(download=archive_with(None))
    manager.monkeypatch.setattr(test_invalid_installation, 'REGISTRY', [{**REGISTRY[0], 'latest_version': {'version': '1.0.7'}}])

    assert manager.ask(LATEST_OF_FOO) == changes()
    assert manager.core.cnr_utils.requests.get.call_args.args[0].rsplit('/', 1)[1] == 'install?version=1.0.7'


def test_the_registry_is_asked_and_the_copy_is_fetched_outside_the_thread_that_serves_the_requests(manager):
    """Both wait for the network, and the server answers no other request while its thread waits."""
    threads = {}

    def told(what, function):
        def call(*args, **kwargs):
            threads[what] = threading.current_thread()
            return function(*args, **kwargs)
        return call

    manager.registry(download=told('the copy', archive_with(None)))
    manager.monkeypatch.setattr(manager.core.cnr_utils.requests, 'get', told('the registry', manager.core.cnr_utils.requests.get))

    assert manager.ask(FOO) == changes()
    assert {what: thread is threading.current_thread() for what, thread in threads.items()} == {'the registry': False, 'the copy': False}


SOURCES = {
    'a registry version': (lambda manager: manager.registry(download=archive_with('demo-a<2\n')), FOO),
    'the nightly of a registry nodepack': (lambda manager: manager.origin('ComfyUI-Foo', 'demo-a<2\n'), NIGHTLY_OF_FOO),
    'a nodepack of a channel': (lambda manager: manager.origin('ComfyUI-Bar', 'demo-a<2\n'), BAR),
}


@pytest.mark.parametrize('source', SOURCES)
def test_the_requirements_are_those_of_the_nodepack_that_would_be_installed(manager, pip, source):
    prepare, params = SOURCES[source]
    manager.use(pip)
    prepare(manager)

    assert manager.ask(params) == changes(('demo-a', '2.0', '1.0', True))


def committed(path, files):
    if not path.exists():
        path.mkdir(parents=True)
        subprocess.run(['git', 'init', '-q', '-b', 'main'], cwd=path, check=True)
    for name, content in files.items():
        (path / name).write_bytes(content)
    for command in (['add', '.'], ['commit', '-q', '-m', 'a commit']):
        subprocess.run(['git', *command], cwd=path, check=True)
    return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=path, check=True, capture_output=True, text=True).stdout.strip()


def cannot_link():
    with tempfile.TemporaryDirectory() as folder:
        try:
            os.symlink('to', os.path.join(folder, 'a-link'))
        except OSError:
            return True
    return False


LINK = pytest.mark.skipif(cannot_link(), reason='this process cannot create a link to a file')


@LINK
@pytest.mark.parametrize('activated', [False, True], ids=['no environment is activated', 'an environment is activated'])
def test_uv_that_is_run_on_its_own_is_asked_only_where_it_does_not_look_for_the_environment_itself(manager, uv, tmp_path_factory, activated):
    """`uv` that no Python of the environment runs looks for a `.venv` from the folder that it runs in, unless VIRTUAL_ENV names the environment."""
    root, on_path = manager.custom_nodes.parent, tmp_path_factory.mktemp('a-folder-with-uv-alone')
    os.symlink(pytest.importorskip('uv').find_uv_bin(), on_path / 'uv')
    variables = {name: value for name, value in uv.variables.items() if name != 'UV_PYTHON'}
    for name in ('UV_PYTHON', 'VIRTUAL_ENV'):
        manager.monkeypatch.delenv(name, raising=False)
    manager.monkeypatch.setenv('PATH', str(on_path))
    for command in (['venv', '--python', sys.executable, str(root / '.venv')], ['pip', 'install', '--python', str(root / '.venv'), 'demo-a==2.0']):
        subprocess.run(['uv', *command], check=True, capture_output=True, env={**os.environ, **variables})
    manager.monkeypatch.chdir(root)
    if activated:
        manager.monkeypatch.setenv('VIRTUAL_ENV', str(root / '.venv'))
        manager.monkeypatch.chdir(tmp_path_factory.mktemp('the-folder-that-the-server-runs-in'))
    manager.monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path_factory.mktemp('a-temporary-folder-elsewhere')))
    status, answer = check_of_foo(manager, SimpleNamespace(base=['uv', 'pip'], variables=variables), 'demo-a>2\ndemo-b\n')

    assert lines_not_checked((status, answer)) == (([], changes(('demo-a', '2.0', '3.0', False))) if activated else (['demo-a>2', 'demo-b'], changes()))
    assert all('the folder of the install' in line['reason'] for line in answer['not_checked'])


@LINK
def test_a_requirements_file_that_links_into_a_submodule_is_read_at_the_commit_that_the_repository_pins(manager, pip):
    manager.use(pip)
    pinned = committed(manager.origins / 'a-submodule', {'requirements.txt': b'demo-a<2\n'})
    committed(manager.origins / 'a-submodule', {'requirements.txt': b'demo-a>2\n'})
    manager.origin('ComfyUI-Foo', submodule='https://github.com/example/a-submodule', pinned=pinned, link='sub/requirements.txt')

    assert manager.ask(NIGHTLY_OF_FOO) == changes(('demo-a', '2.0', '1.0', True))


@LINK
def test_a_requirements_file_that_links_to_a_file_that_the_repository_does_not_have_is_no_requirement_as_for_an_install(manager):
    manager.origin('ComfyUI-Foo', link='a-file-that-is-not-there.txt')

    assert manager.ask(NIGHTLY_OF_FOO) == changes()


@LINK
def test_a_requirements_file_that_links_out_of_the_repository_is_not_read(manager, pip, tmp_path):
    manager.use(pip)
    (tmp_path / 'outside.txt').write_text('demo-a<2\n')
    manager.origin('ComfyUI-Foo', link=str(tmp_path / 'outside.txt'))

    assert manager.ask(NIGHTLY_OF_FOO) == (422, 'requirements.txt is a link to a file outside the repository')


@LINK
def test_a_requirements_file_that_links_to_a_file_of_the_repository_is_checked(manager, pip):
    manager.use(pip)
    manager.origin('ComfyUI-Foo', 'demo-a<2\n', link='pinned.txt')

    assert manager.ask(NIGHTLY_OF_FOO) == changes(('demo-a', '2.0', '1.0', True))


def test_the_clone_of_a_check_has_the_last_commit_alone_and_the_submodule_at_the_commit_that_it_pins(manager, tmp_path):
    committed(manager.origins / 'a-submodule', {'a-file': b'as the submodule had it first'})
    pinned = committed(manager.origins / 'a-submodule', {'a-file': b'as the repository pins it'})
    committed(manager.origins / 'a-submodule', {'a-file': b'as the submodule has it now'})
    origin = manager.origin('ComfyUI-Foo', 'demo-a<2\n', submodule='https://github.com/example/a-submodule', pinned=pinned)
    subprocess.run(['git', 'commit', '-q', '--allow-empty', '-m', 'a later commit'], cwd=origin, check=True)

    manager.core.clone_last_commit(origin.as_uri(), str(tmp_path / 'clone'))

    commits = [subprocess.run(['git', 'rev-list', '--count', 'HEAD'], cwd=tmp_path / path, check=True, capture_output=True, text=True).stdout.strip()
               for path in ('clone', 'clone/sub')]
    assert commits == ['1', '1']
    assert (tmp_path / 'clone/sub/a-file').read_text() == 'as the repository pins it'


def a_version_that_the_registry_does_not_have(manager):
    manager.monkeypatch.setattr(manager.core.cnr_utils.requests, 'get', Mock(return_value=SimpleNamespace(status_code=404)))


def a_repository_that_is_a_folder(manager):
    manager.monkeypatch.setattr(test_invalid_installation, 'REGISTRY', [
        {**REGISTRY[0], 'repository': str(manager.origin('ComfyUI-Foo', 'demo-a<2\n'))}])


FAILURES = {
    'a download that fails': (lambda manager: manager.registry(download=refused), FOO, 'Connection refused'),
    'an archive that is not a ZIP': (lambda manager: manager.registry(download=block_page), FOO, 'comfyui-foo@1.0.1'),
    'a repository that cannot be cloned': (lambda manager: None, NIGHTLY_OF_FOO, 'ComfyUI-Foo'),
    'a submodule that cannot be cloned': (
        lambda manager: manager.origin('ComfyUI-Foo', 'demo-a<2\n', submodule='https://github.com/example/a-repository-that-is-gone'),
        NIGHTLY_OF_FOO, 'a-repository-that-is-gone'),
    'an address that an install does not clone': (a_repository_that_is_a_folder, NIGHTLY_OF_FOO, 'Invalid git url'),
}


@pytest.mark.parametrize('failure', FAILURES)
def test_a_check_that_cannot_be_made_is_answered_with_the_reason(manager, failure):
    prepare, params, reason = FAILURES[failure]
    prepare(manager)

    status, answer = manager.ask(params)

    assert status == 422
    assert reason in answer


def a_folder_in_the_place_of_the_install(manager):
    manager.registry(download=refused)
    (manager.custom_nodes / 'comfyui-foo').mkdir()


FAILS_AT_ONCE = {
    'a version that the registry does not have': (a_version_that_the_registry_does_not_have, FOO, 'comfyui-foo@1.0.1'),
    'a folder that is in the place of the install': (a_folder_in_the_place_of_the_install, FOO, 'Install path already exists'),
}


@pytest.mark.parametrize('failure', FAILS_AT_ONCE)
def test_a_request_that_the_install_fails_at_once_is_refused_with_the_reason_of_that_failure(manager, failure):
    prepare, params, reason = FAILS_AT_ONCE[failure]
    prepare(manager)

    status, answer = manager.ask(params)

    assert status == 400
    assert reason in answer


def version_that_is_disabled(manager):
    test_invalid_installation.pack(manager.custom_nodes / '.disabled/comfyui-foo@1_0_1', 'comfyui-foo', '1.0.1', True, None)


RESOLVED_TOGETHER = {
    'an install': (lambda manager: None, FOO),
    'an install that skips the post install': (lambda manager: None, {**FOO, 'skip_post_install': True}),
    'an enable': (version_that_is_disabled, FOO),
}


@pytest.mark.parametrize('resolver_of_this_start', ['ran', 'failed'])
@pytest.mark.parametrize('prepare, params', RESOLVED_TOGETHER.values(), ids=RESOLVED_TOGETHER)
def test_with_the_unified_resolver_no_check_is_made_and_the_answer_says_so(manager, prepare, params, resolver_of_this_start):
    """The next start resolves the requirements of all nodepacks that are in custom_nodes by then together. It reads config.ini again, whatever the resolver of this start did."""
    manager.registry(download=archive_with('demo-a<2\n'))
    prepare(manager)
    manager.monkeypatch.setattr(manager.core.manager_util, 'unified_resolver_configured', True)
    manager.monkeypatch.setattr(manager.core.manager_util, 'use_unified_resolver', resolver_of_this_start == 'ran')

    status, answer = manager.ask(params)

    assert (status, manager.core.manager_downloader.download_url.call_count) == (422, 0)
    assert 'use_unified_resolver' in answer


def test_with_the_unified_resolver_a_check_is_made_where_dependency_management_is_off(manager, pip):
    """A start does not run the resolver then, and the start that carries the install out runs its lines."""
    manager.use(pip)
    manager.registry(download=archive_with('demo-a<2\n'))
    manager.monkeypatch.setattr(manager.core.manager_util, 'unified_resolver_configured', True)
    manager.monkeypatch.setattr(manager.core.manager_util, 'dependency_management_enabled', False)

    assert manager.ask(FOO) == changes(('demo-a', '2.0', '1.0', True))


def line_that_cannot_be_resolved(manager):
    manager.registry(download=archive_with('demo-a>5\n'))


@pytest.mark.parametrize('prepare, params', [
    *SOURCES.values(), *((prepare, params) for prepare, params, _ in FAILURES.values()), (line_that_cannot_be_resolved, FOO),
], ids=[*SOURCES, *FAILURES, 'a line that cannot be resolved'])
def test_nothing_is_left_in_the_temporary_folder_or_in_custom_nodes_and_nothing_is_scheduled(manager, pip, prepare, params):
    manager.use(pip)
    prepare(manager)
    manager.ask(params)

    assert manager.left() == NOTHING_LEFT


ONLY_ASKS = {
    'a request that would replace the action': ('1.0.0', [('demo-a', '2.0', '1.0', True)]),
    'a request that would cancel the action and take the deletion of the folder back': ('1.0.1', []),
}


@pytest.mark.parametrize('installed, change', ONLY_ASKS.values(), ids=ONLY_ASKS)
def test_a_check_leaves_what_is_scheduled_for_the_nodepack(manager, pip, installed, change):
    """An uninstall is scheduled and the deletion of the folder is put off. The queue would change both for the request; the check only asks."""
    manager.use(pip)
    folder = test_invalid_installation.pack(manager.custom_nodes / 'comfyui-foo', 'comfyui-foo', version=installed, tracking=True)
    manager.registry(download=archive_with('demo-a<2\n'))
    reload(manager.core)
    manager.reserved_actions.request('comfyui-foo', manager.core.unified_manager.check_uninstall('comfyui-foo', False))
    manager.core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(folder)])

    def scheduled():
        return manager.reserved_actions.view(), len(manager.core.put_off_deletions())

    before = scheduled()

    assert before == ({'comfyui-foo': {'kind': 'uninstall', 'version': None}}, 1)
    assert manager.ask(FOO) == changes(*change)
    assert scheduled() == before


def not_permitted(*args, **kwargs):
    raise PermissionError(13, 'Permission denied', 'a-folder-of-the-system')


@pytest.mark.parametrize('module, function', [('tempfile', 'mkdtemp'), ('manager_util', 'force_rmtree')],
                         ids=['a temporary folder that cannot be made', 'a temporary folder that cannot be removed'])
def test_a_folder_that_the_system_does_not_permit_is_not_answered_as_a_flagged_version(manager, module, function):
    manager.registry()
    manager.monkeypatch.setattr(getattr(manager.core, module), function, not_permitted)

    status, answer = manager.ask(FOO)

    assert status == 500
    assert 'a-folder-of-the-system' not in answer


def flagged(manager):
    manager.registry(status='NodeVersionStatusFlagged')


def no_repository(manager):
    manager.monkeypatch.setattr(test_invalid_installation, 'REGISTRY', [{**REGISTRY[0], 'repository': ''}])


LEVEL = [
    ('a registry version at a level that allows no install', FOO, ()),
    ('a nightly at a level that allows a registry version alone', NIGHTLY_OF_FOO, ('middle',)),
    ('a nodepack of a channel at such a level', BAR, ('middle',)),
]


@GLOB
@pytest.mark.parametrize('params, allowed_levels', [row[1:] for row in LEVEL], ids=[row[0] for row in LEVEL])
def test_an_install_task_that_the_worker_fails_for_the_security_level_is_answered_with_403(manager, params, allowed_levels):
    manager.registry()

    assert manager.install(params, allowed_levels) == 'failed'
    assert manager.ask(params, allowed_levels=allowed_levels) == (403, '')
    assert (manager.left(), manager.core.manager_downloader.download_url.call_count) == (NOTHING_LEFT, 0)


FLAGGED = 'This action is not allowed by the current security configuration. See the terminal for details.'
REASONS = {
    'the latest version of a nodepack that the registry does not have': (
        lambda manager: None, {**LATEST_OF_FOO, 'id': 'zz-nowhere'}, "Cannot resolve install target: 'zz-nowhere@latest'"),
    'a flagged version': (flagged, FOO, FLAGGED),
    'a nightly that the nodepack does not provide': (no_repository, NIGHTLY_OF_FOO, "Node 'comfyui-foo@nightly' not found in "),
}


@GLOB
@pytest.mark.parametrize('refusal', REASONS)
def test_an_install_task_that_the_worker_fails_with_a_reason_is_answered_with_that_reason(manager, refusal):
    prepare, params, reason = REASONS[refusal]
    manager.registry()
    prepare(manager)

    reported = manager.install(params)

    assert reported.startswith(reason)
    assert manager.ask(params) == (400, reported)
    assert (manager.left(), manager.core.manager_downloader.download_url.call_count) == (NOTHING_LEFT, 0)


def test_a_refusal_for_the_security_level_logs_the_message_of_the_level(manager, caplog):
    manager.ask(NIGHTLY_OF_FOO, allowed_levels=('middle',))
    manager.ask(FOO, allowed_levels=())

    assert [message for message in caplog.messages if message.startswith('middle')] == ['middle+', 'middle']


def test_a_request_that_is_not_sent_as_json_is_refused(manager):
    assert manager.ask(FOO, content_type='text/plain') == (400, 'Invalid Content-Type for this endpoint. Use application/json.')


@GLOB
@pytest.mark.parametrize('params, text', [
    (b'{"id": ', 'Invalid JSON body'),
    ({'id': 'comfyui-foo', 'version': '1.0.1'}, 'Invalid install data: '),
    ({**FOO, 'channel': 'https://example.invalid/channel'}, 'Invalid install data: '),
], ids=['a body that is not JSON', 'no selected version', 'a channel that the Manager does not name'])
def test_a_request_that_is_not_the_parameters_of_an_install_task_is_refused(manager, params, text):
    status, answer = manager.ask(params)

    assert status == 400
    assert answer.startswith(text)


@LEGACY
@pytest.mark.parametrize('refusal', REFUSALS)
def test_a_row_whose_install_the_legacy_server_refuses_is_refused_with_the_same_status_and_text(manager, refusal):
    row, allowed_levels, prepare, (status, text, _) = REFUSALS[refusal]
    manager.registry()
    if prepare is not None:
        prepare(manager.core)

    assert manager.queue(row, allowed_levels) == ((status, text), [])
    assert manager.ask(row, allowed_levels=allowed_levels) == (status, text)
    assert (manager.left(), manager.core.manager_downloader.download_url.call_count) == (NOTHING_LEFT, 0)


@LEGACY
def test_a_row_whose_install_the_legacy_worker_holds_to_a_higher_level_is_refused_as_by_the_level(manager, pip):
    manager.use(pip)
    manager.origin('ComfyUI-Bar', 'demo-a<2\n')
    clone = manager.core.clone_last_commit
    manager.monkeypatch.setattr(manager.core, 'clone_last_commit', Mock(side_effect=clone))

    assert manager.queue(NOT_A_VERSION_OF_BAR, ('middle',))[0] == (200, None)
    assert manager.ask(NOT_A_VERSION_OF_BAR, allowed_levels=('middle',)) == (403, SECURITY_ERROR)
    assert manager.core.clone_last_commit.call_count == 0
    assert manager.ask(NOT_A_VERSION_OF_BAR) == changes(('demo-a', '2.0', '1.0', True))


@LEGACY
@pytest.mark.parametrize('prepare, row, reason', [
    (lambda manager: None, {**LATEST_OF_FOO, 'id': 'zz-nowhere'}, "Cannot resolve install target: 'zz-nowhere@latest'"),
    (flagged, FOO, FLAGGED),
], ids=['the latest version of a nodepack that the registry does not have', 'a flagged version'])
def test_a_row_whose_install_the_legacy_worker_fails_with_a_reason_is_answered_with_that_reason(manager, prepare, row, reason):
    manager.registry()
    prepare(manager)

    assert manager.queue(row)[0] == (200, None)
    assert manager.ask(row) == (400, reason)
    assert (manager.left(), manager.core.manager_downloader.download_url.call_count) == (NOTHING_LEFT, 0)
