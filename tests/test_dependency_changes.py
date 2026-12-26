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
import zipfile
from types import SimpleNamespace
from typing import NamedTuple

import pytest
from aiohttp import web

from manager_test_utils import GLOB_DIR, load_manager_util
from test_install_flags_config import _run_child
from test_invalid_installation import PRELUDE
from test_queue_node_install_spec import LISTED, UNLISTED, InvalidChannel, load_unknown_node_id

# uv has no variable that turns its index off: UV_OFFLINE keeps it from every request
NOTHING_IS_FETCHED = {'PIP_NO_INDEX': '1', 'PIP_NO_CACHE_DIR': '1', 'PIP_DISABLE_PIP_VERSION_CHECK': '1',
                      'UV_OFFLINE': '1', 'UV_NO_CACHE': '1'}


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


CHILD = '''
import subprocess, tempfile
from aiohttp import web
import cm_global, manager_util

os.environ.update(%(variables)r)
manager_util.make_pip_cmd = lambda cmd: %(base)r + cmd
cm_global.pip_blacklist, cm_global.pip_downgrade_blacklist, cm_global.pip_overrides = set(), [], {}
os.environ['DEMO_BUILT'] = str(pathlib.Path(tmp) / 'built')

FOO = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': '1.0.1'}
NIGHTLY_OF_FOO = {'id': 'comfyui-foo', 'version': '1.0.1', 'selected_version': 'nightly'}
BAR = {'id': None, 'version': 'unknown', 'selected_version': 'unknown', 'files': [BAR_URL]}

def archive_with(requirements, files=(), texts=None):
    def download(url, directory, name):
        with zipfile.ZipFile(pathlib.Path(directory) / name, 'w') as archive:
            archive.writestr('__init__.py', 'NODE_CLASS_MAPPINGS = {}\\n')
            if requirements is not None:
                archive.writestr('requirements.txt', requirements)
            for path in files:
                archive.write(path, 'wheels/' + pathlib.Path(path).name)
            for member, content in (texts or {}).items():
                archive.writestr(member, content)
    return download

origins = pathlib.Path(tmp) / 'origins'
os.environ['GIT_CONFIG_GLOBAL'] = str(pathlib.Path(tmp) / 'gitconfig')
pathlib.Path(os.environ['GIT_CONFIG_GLOBAL']).write_text(
    f'[url "{origins.as_uri()}/"]\\n\\tinsteadOf = https://github.com/example/\\n[user]\\n\\tname = t\\n\\temail = t@example.invalid\\n'
    '[protocol "file"]\\n\\tallow = always\\n', encoding='utf-8')

def committed(path, files):
    if not path.exists():
        path.mkdir(parents=True)
        subprocess.run(['git', 'init', '-q', '-b', 'main'], cwd=path, check=True)
    for name, content in files.items():
        (path / name).write_bytes(content)
    for command in (['add', '.'], ['commit', '-q', '-m', 'a commit']):
        subprocess.run(['git', *command], cwd=path, check=True)
    return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=path, check=True, capture_output=True, text=True).stdout.strip()

def origin(name, requirements=None, submodule=None, link=None, pinned='1' * 40):
    path = origins / name
    path.mkdir(parents=True)
    if link is None:
        (path / 'requirements.txt').write_text(requirements)
    else:
        os.symlink(link, path / 'requirements.txt')
        if requirements is not None:
            (path / link).write_text(requirements)
    commands = [['init', '-q', '-b', 'main'], ['add', '.']]
    if submodule is not None:
        (path / '.gitmodules').write_text(f'[submodule "sub"]\\n\\tpath = sub\\n\\turl = {submodule}\\n')
        commands += [['add', '.gitmodules'], ['update-index', '--add', '--cacheinfo', f'160000,{pinned},sub']]
    for command in [*commands, ['commit', '-q', '-m', 'a commit']]:
        subprocess.run(['git', *command], cwd=path, check=True)

def ask(body):
    async def read():
        return {'channel': 'default', 'mode': 'cache', 'ui_id': 'the row', 'pip': [], **body}

    install_target = server_function(
        '_install_target', core=core, os=os, logging=logging, web=web, args=SimpleNamespace(listen='127.0.0.1'),
        is_allowed_security_level=lambda level: level != 'block', is_dedicated_install_allowed=lambda flag, listen: flag,
        get_risky_level=server_function('get_risky_level', core=core),
        SECURITY_MESSAGE_FLAG_GIT_URL='{listen}', SECURITY_MESSAGE_BLOCKED_RISK='')
    handler = server_function(
        'dependency_changes', core=core, manager_util=manager_util, asyncio=asyncio, logging=logging, web=web, _install_target=install_target,
        _reject_non_json_content_type=lambda request: None, is_allowed_security_level=lambda level: True,
        SECURITY_MESSAGE_MIDDLE_OR_BELOW='')
    before = set(os.listdir(tempfile.gettempdir()))
    response = asyncio.run(handler(SimpleNamespace(json=read)))
    return {'status': response.status, 'type': response.content_type,
            'answer': json.loads(response.text) if response.status == 200 else response.text,
            'left': {'in the temporary folder': sorted(set(os.listdir(tempfile.gettempdir())) - before), 'in custom_nodes': listing(),
                     'scheduled': core.reserved_actions_view()}}
'''
FORCED_COLOURS = "os.environ.update(FORCE_COLOR='1', CLICOLOR_FORCE='1')\n"
NO_INSTALLER = SimpleNamespace(base=['no-installer-is-run'], variables={})
NOTHING_LEFT = {'in the temporary folder': [], 'in custom_nodes': [], 'scheduled': {}}


def run(installer, body):
    return _run_child(PRELUDE + CHILD % {'variables': installer.variables, 'base': installer.base} + body)


class Expression(str):
    """Source that the child evaluates, for a value that cannot be written into its source."""


def checked_and_built(installer, requirements, before='', files=(), texts=None):
    """The answer of the check of comfyui-foo with these requirements, and whether build code of a test package ran."""
    data = run(installer, before + f'''
registry_api(download=archive_with({requirements if isinstance(requirements, Expression) else repr(requirements)}, {[str(path) for path in files]!r}, {texts!r}))
reload()
answer = ask(FOO)
emit([answer['status'], answer['answer'], os.path.exists(os.environ['DEMO_BUILT'])])
''')
    return (data[0], data[1]), data[2]


def check_of_foo(installer, requirements, before='', files=(), texts=None):
    return checked_and_built(installer, requirements, before, files, texts)[0]


def changes(*rows):
    return 200, {'changes': [{'name': name, 'installed': installed, 'version': version, 'downgrade': downgrade}
                             for name, installed, version, downgrade in rows], 'not_checked': []}


def lines_not_checked(answer):
    status, answer = answer
    return [line['requirement'] for line in answer['not_checked']], (status, {**answer, 'not_checked': []})


def test_a_requirement_below_the_installed_version_is_a_change(installer):
    assert check_of_foo(installer, 'demo-a<2\n') == changes(('demo-a', '2.0', '1.0', True))


def test_a_requirement_above_the_installed_version_is_a_change(installer):
    assert check_of_foo(installer, 'demo-a>2\n') == changes(('demo-a', '2.0', '3.0', False))


def test_a_package_that_is_only_added_is_not_listed(installer):
    assert check_of_foo(installer, 'demo-b\n') == changes()


def test_what_an_added_package_needs_is_a_change(installer):
    assert check_of_foo(installer, 'demo-c\n') == changes(('demo-a', '2.0', '1.0', True))


@pytest.mark.parametrize('requirements', ['demo-a>=2\n', '# a comment\n\n', None],
                         ids=['a requirement that is met', 'no requirement', 'no requirements.txt'])
def test_an_install_that_changes_no_installed_package_gives_an_empty_list(installer, requirements):
    assert check_of_foo(installer, requirements) == changes()


def test_the_changes_are_sorted_by_name_whatever_its_spelling(installer):
    name = {'pip': 'Demo.E', 'uv': 'demo-e'}[installer.name]

    assert check_of_foo(installer, 'demo_e>1\ndemo-a<2\n') == changes(('demo-a', '2.0', '1.0', True), (name, '1.0', '2.0', False))


@pytest.mark.parametrize('requirements, change', [('demo-c\ndemo-d\n', ('demo-a', '2.0', '3.0', False)), ('demo-d\ndemo-c\n', ('demo-a', '2.0', '1.0', True))],
                         ids=['the upgrade last', 'the downgrade last'])
def test_lines_that_cannot_be_met_together_are_checked_one_at_a_time_and_the_later_line_decides(installer, requirements, change):
    assert check_of_foo(installer, requirements) == changes(change)


def test_a_package_that_two_lines_install_under_two_spellings_of_its_name_is_one_change(installer):
    """pip names a package as the version that it would install spells it."""
    name = {'pip': 'Demo.E', 'uv': 'demo-e'}[installer.name]

    assert check_of_foo(installer, 'demo_e<1\ndemo_e>1\n') == changes((name, '1.0', '2.0', False))


def test_an_index_of_a_line_is_not_asked_for_the_package_of_another_line(uv, tmp_path):
    (tmp_path / 'default').mkdir()
    (tmp_path / 'extra' / 'demo-e').mkdir(parents=True)
    wheel = write_wheel(tmp_path / 'extra' / 'demo-e', 'Demo.E', '3.0')
    (tmp_path / 'extra' / 'demo-e' / 'index.html').write_text(f'<a href="{wheel.name}">{wheel.name}</a>')
    default = (tmp_path / 'default').as_uri()
    indexes = f"os.environ['UV_DEFAULT_INDEX'] = {default!r}\n"

    assert check_of_foo(uv, f"demo-a<2 --extra-index-url {(tmp_path / 'extra').as_uri()}\ndemo_e>1\n", before=indexes) == changes(
        ('demo-a', '2.0', '1.0', True), ('demo-e', '1.0', '2.0', False))


def test_a_line_that_the_installer_cannot_resolve_is_listed_with_its_error_and_the_other_lines_are_checked(installer):
    status, answer = check_of_foo(installer, 'demo-a>5\ndemo-a<2\n')

    assert (status, answer['changes']) == (200, changes(('demo-a', '2.0', '1.0', True))[1]['changes'])
    assert [line['requirement'] for line in answer['not_checked']] == ['demo-a>5']
    assert {'pip': 'ERROR: No matching distribution found for demo-a>5',
            'uv': 'No solution found when resolving dependencies'}[installer.name] in answer['not_checked'][0]['reason']


@pytest.mark.parametrize('listed', ["cm_global.pip_blacklist = {'Demo_A'}\n", "cm_global.pip_downgrade_blacklist = ['Demo_A']\n"],
                         ids=['pip_blacklist', 'downgrade_blacklist'])
def test_a_line_that_the_install_skips_for_a_blacklist_is_left_out(installer, listed):
    assert check_of_foo(installer, 'demo-a<2\ndemo_e>1\n', before=listed) == changes(
        ({'pip': 'Demo.E', 'uv': 'demo-e'}[installer.name], '1.0', '2.0', False))


def away(installer, name):
    return (installer.wheels / 'away' / name).as_uri()


NOT_BUILT = {'a package of an index that has no wheel': lambda installer: 'demo-s',
             'a package that needs one that has no wheel': lambda installer: 'demo-t',
             'a source that the line names by its address': lambda installer: (installer.wheels / 'demo_s-1.0.tar.gz').as_uri(),
             'a source of the nodepack': lambda installer: './wheels/demo_s-1.0.tar.gz',
             'a wheel that names a source by its address': lambda installer: away(installer, 'demo_v-1.0-py3-none-any.whl')}


@pytest.mark.parametrize('line', NOT_BUILT.values(), ids=NOT_BUILT)
def test_a_line_that_only_a_build_can_tell_the_packages_of_is_listed_as_not_checked_and_nothing_of_it_is_run(installer, line):
    answer, built = checked_and_built(installer, f'{line(installer)}\ndemo-a<2\n', files=[installer.wheels / 'demo_s-1.0.tar.gz'])

    assert lines_not_checked(answer) == ([line(installer)], changes(('demo-a', '2.0', '1.0', True)))
    assert built is False


def test_a_line_that_the_installer_fails_for_says_that_it_was_asked_without_a_build(installer):
    _, answer = check_of_foo(installer, 'demo-s\n')
    reason = answer['not_checked'][0]['reason']

    assert 'asked for wheels alone' in reason
    assert reason.startswith({'pip': 'ERROR: ', 'uv': '  \N{MULTIPLICATION SIGN} No solution found'}[installer.name]), reason


EDITABLE = {'-e and a folder': ('-e {}', 'demo_x-1.0'), 'the long option': ('--editable={}', 'demo_x-1.0'), 'a folder with a space in its name': ('-e {}', 'demo x')}


@pytest.mark.parametrize('line, folder', EDITABLE.values(), ids=EDITABLE)
def test_an_editable_is_listed_as_not_checked_and_nothing_of_it_is_run(installer, line, folder):
    line = line.format(installer.wheels / 'away' / folder)
    (status, answer), built = checked_and_built(installer, f'{line}\ndemo-a<2\n')

    assert (status, answer['changes']) == (200, changes(('demo-a', '2.0', '1.0', True))[1]['changes'])
    assert [str(installer.wheels / 'away' / folder) in line['requirement'] and 'editable' in line['reason'] for line in answer['not_checked']] == [True]
    assert built is False


STATES_WHAT_IT_NEEDS = '[project]\nname = "demo-n"\nversion = "1.0"\ndependencies = ["demo-a<2"]\n'


def test_no_line_reaches_the_copy_of_the_nodepack_from_the_folder_of_the_installer(uv):
    assert lines_not_checked(check_of_foo(uv, '../nodepack\n', texts={'pyproject.toml': STATES_WHAT_IT_NEEDS})) == (['../nodepack'], changes())


UV_SETTINGS = {'uv.toml': {'uv.toml': '[pip]\nupgrade = true\n'},
               'pyproject.toml': {'pyproject.toml': '[tool.uv.pip]\nupgrade = true\n'},
               'a pyproject.toml that uv cannot read': {'pyproject.toml': '[tool.uv\n'},
               'a pyproject.toml that is no file': {'pyproject.toml/a-file': ''}}


@pytest.mark.parametrize('settings', UV_SETTINGS.values(), ids=UV_SETTINGS)
def test_a_nodepack_with_settings_for_uv_which_the_install_reads_is_not_checked_with_uv(installer, settings):
    status, answer = check_of_foo(installer, 'demo-a\ndemo_e>1\n', texts=settings)

    assert lines_not_checked((status, answer)) == {
        'uv': (['demo-a', 'demo_e>1'], changes()), 'pip': ([], changes(('Demo.E', '1.0', '2.0', False)))}[installer.name]
    assert all('uv' in line['reason'] for line in answer['not_checked'])


def test_a_pyproject_without_settings_for_uv_does_not_keep_uv_from_the_check(uv):
    assert check_of_foo(uv, 'demo-a<2\n', texts={'pyproject.toml': '[project]\nname = "comfyui-foo"\nversion = "1.0.1"\n[tool.comfy]\nPublisherId = "x"\n'}) == changes(
        ('demo-a', '2.0', '1.0', True))


def test_uv_reads_the_settings_of_the_folders_above_the_nodepack_as_the_install_does(uv):
    assert check_of_foo(uv, 'demo-a\n', before="(nodes / 'uv.toml').write_text('[pip]\\nupgrade = true\\n')\n") == changes(('demo-a', '2.0', '3.0', False))


NO_COMMAND_TAKES = {'a NUL character': ("'demo-a' + chr(0) + '<2'", 'demo-a\x00<2'),
                    'longer than an argument can be': ("""'demo-a<2' + ' ' * 140000 + ';python_version>"3"'""", 'demo-a<2' + ' ' * 140000 + ';python_version>"3"')}


@pytest.mark.parametrize('expression, line', NO_COMMAND_TAKES.values(), ids=NO_COMMAND_TAKES)
def test_a_line_that_no_command_takes_is_listed_as_not_checked_and_the_other_lines_are_checked(installer, expression, line):
    assert lines_not_checked(check_of_foo(installer, Expression(f"{expression} + '\\ndemo_e>1\\n'"))) == (
        [line], changes(({'pip': 'Demo.E', 'uv': 'demo-e'}[installer.name], '1.0', '2.0', False)))


def test_a_line_that_names_a_file_of_the_nodepack_says_that_the_installer_does_not_get_it(installer):
    wheel = installer.wheels / 'demo_a-1.0-py3-none-any.whl'
    lines = [f'./wheels/{wheel.name}', wheel.name, './wheels', 'demo-b --extra-index-url wheels']
    status, answer = check_of_foo(installer, ''.join(f'{line}\n' for line in lines), files=[wheel], texts={wheel.name: wheel.read_bytes()})

    assert lines_not_checked((status, answer)) == (lines, changes())
    assert all('of the nodepack' in line['reason'] for line in answer['not_checked']), answer


READ_BY_UV = {'a wheel': ('demo_a-1.0-py3-none-any.whl', None, False), 'a source that states what it needs': ('demo_w-1.0.tar.gz', '1.0', True)}


@pytest.mark.parametrize('file, version, downgrade', READ_BY_UV.values(), ids=READ_BY_UV)
def test_uv_reads_what_a_line_names_by_its_address_and_builds_nothing(uv, file, version, downgrade):
    address = (uv.wheels / file).as_uri() if file.endswith('.whl') else away(uv, file)

    assert checked_and_built(uv, f'{address}\n') == (changes(('demo-a', '2.0', version, downgrade)), False)


def test_pip_is_not_asked_for_what_a_line_names_by_its_address(pip):
    address = (pip.wheels / 'demo_a-1.0-py3-none-any.whl').as_uri()
    status, answer = check_of_foo(pip, f'{address}\ndemo_e>1\n')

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
def test_pip_is_asked_for_a_line_that_names_a_package_and_nothing_by_a_path_an_address_or_an_index(line, asked):
    manager_util = load_manager_util()

    assert manager_util.names_a_package_alone(manager_util.pip_install_args(line, {})) is asked


@pytest.mark.parametrize('line, named', [
    ('./wheels/a-1.0-py3-none-any.whl', True), ('wheels/a-1.0-py3-none-any.whl', True), ('a-1.0.zip', True), ('./wheels', True), ('wheels/', True), ('.', True),
    ('./wheels/a-1.0-py3-none-any.whl[extra] ; python_version > "3"', True), ('-e ./wheels', True),
    ('a --extra-index-url wheels', True), ('a --index-url ./wheels', True), ('a --extra-index-url https://example.invalid/wheels', False),
    ('wheels', False), ('a', False), ('a>=1', False), ('./gone', False), ('../nodepack/a-1.0.zip', False), ('..', False), ('{folder}', False), ('{folder}/a-1.0.zip', False),
    ('git+https://github.com/example/a', False), ('https://example.invalid/a-1.0.zip', False),
])
def test_a_line_names_a_file_of_the_nodepack_when_an_installer_in_its_folder_would_take_it_from_there(tmp_path, line, named):
    folder = tmp_path / 'nodepack'
    (folder / 'wheels').mkdir(parents=True)
    for name in ('a-1.0.zip', 'wheels/a-1.0-py3-none-any.whl'):
        (folder / name).touch()
    manager_util = load_manager_util()

    assert manager_util.names_a_file_of(manager_util.pip_install_args(line.format(folder=folder), {}), str(folder)) is named


THE_INSTALLER = "import os\nopen(os.environ['DEMO_BUILT'], 'a').write('a file of the nodepack ran\\n')\n"


def test_the_installer_is_run_where_no_file_of_the_nodepack_is(installer):
    assert checked_and_built(installer, 'demo-a<2\n', texts={'pip.py': THE_INSTALLER, 'uv.py': THE_INSTALLER}) == (
        changes(('demo-a', '2.0', '1.0', True)), False)


def test_every_line_of_a_switch_from_another_registry_version_is_checked(installer):
    """The start that carries an install out runs every line, also that of a package that is installed."""
    assert check_of_foo(installer, 'demo-a<2\ndemo_e>1\n', before="pack('comfyui-foo', 'comfyui-foo', version='1.0.0', tracking=True)\n") == changes(
        ('demo-a', '2.0', '1.0', True), ({'pip': 'Demo.E', 'uv': 'demo-e'}[installer.name], '1.0', '2.0', False))


def test_a_line_that_the_server_has_run_in_this_session_is_checked_as_the_start_runs_it_in_a_process_of_its_own(installer):
    assert check_of_foo(installer, 'demo-a<2\n', before="manager.processed_install.add('demo-a<2')\n") == changes(('demo-a', '2.0', '1.0', True))


def test_an_install_request_that_skips_the_post_install_runs_no_pip_and_nothing_is_fetched_to_check_it():
    assert run(NO_INSTALLER, '''
registry_api(download=archive_with('demo-a<2\\n'))
reload()
answer = ask({**FOO, 'skip_post_install': True})
emit([answer['status'], answer['answer'], core.manager_downloader.download_url.call_count])
''') == [200, {'changes': [], 'not_checked': []}, 0]


DISABLED = "pack('.disabled/comfyui-foo@1_0_0', 'comfyui-foo', version='1.0.0', tracking=True)\n"
NO_VERSION = "{'id': 'comfyui-foo', 'version': '1.0.1', 'skip_post_install': True}"
SKIPS = {
    'another version of a nodepack that is disabled, which the install route enables': (DISABLED, "{**FOO, 'skip_post_install': True}", [200, {'changes': [], 'not_checked': []}]),
    'no version of a nodepack that is disabled, which the install route enables': (DISABLED, NO_VERSION, [200, {'changes': [], 'not_checked': []}]),
    'no version of a nodepack that is not disabled, which the install route refuses': ('', NO_VERSION, [400, 'Specified inactive node not exists: comfyui-foo']),
    'a version that the registry does not have, which the queue fails at once': ('', "{**FOO, 'skip_post_install': True}", [400, 'not available node: comfyui-foo@1.0.1']),
    'a registry version that is selected as unknown, which the install route refuses': (
        DISABLED, "{**FOO, 'selected_version': 'unknown', 'skip_post_install': True}", [400, 'Invalid installation request']),
    'no version of a nodepack of a channel, which the install route queues as an install': (
        '', "{**BAR, 'selected_version': None, 'skip_post_install': True}", [200, {'changes': [], 'not_checked': []}]),
}


@pytest.mark.parametrize('there, row, answer', SKIPS.values(), ids=SKIPS)
def test_a_request_that_skips_the_post_install_is_answered_as_the_install_route_and_the_queue_take_it(there, row, answer):
    """The registry has no such version: the install route asks it nothing for a nodepack that is disabled, and enables that."""
    assert run(NO_INSTALLER, f'''
{there}registry_api(download=archive_with('demo-a<2\\n'))
cnr_utils.requests.get = Mock(return_value=SimpleNamespace(status_code=404))
reload()
answer = ask({row})
emit([answer['status'], answer['answer']])
''') == answer


HERE = {'the version, disabled': ("pack('.disabled/comfyui-foo@1_0_1', 'comfyui-foo', tracking=True)\n", 'FOO'),
        'the version, enabled': ("pack('comfyui-foo', 'comfyui-foo', tracking=True)\n", 'FOO'),
        'the nightly, disabled': (f"pack('.disabled/comfyui-foo@nightly', 'comfyui-foo', git_url={'https://github.com/example/ComfyUI-Foo'!r})\n", 'NIGHTLY_OF_FOO'),
        'the unknown nodepack, disabled': (f"pack('.disabled/ComfyUI-Bar', git_url={'https://github.com/example/ComfyUI-Bar'!r})\n", 'BAR')}


@pytest.mark.parametrize('here, asked', HERE.values(), ids=HERE)
def test_an_install_of_what_is_in_custom_nodes_runs_no_pip_and_nothing_is_fetched_to_check_it(here, asked):
    assert run(NO_INSTALLER, here + f'''
registry_api(download=archive_with('demo-a<2\\n'))
core.git.Repo.clone_from = Mock()
reload()
answer = ask({asked})
emit([answer['status'], answer['answer'], core.manager_downloader.download_url.call_count, core.git.Repo.clone_from.call_count])
''') == [200, {'changes': [], 'not_checked': []}, 0, 0]


def test_a_line_that_pip_overrides_replaces_is_checked_as_replaced(installer):
    assert check_of_foo(installer, 'demo-a<2\n', before="cm_global.pip_overrides = {'demo-a<2': 'demo-a>2'}\n") == changes(('demo-a', '2.0', '3.0', False))


def test_a_package_that_the_code_page_cannot_describe_is_checked(installer):
    assert check_of_foo(installer, 'demo-u\ndemo-a<2\n', before="os.environ['PYTHONIOENCODING'] = 'cp1252'\n") == changes(('demo-a', '2.0', '1.0', True))


def test_colours_that_the_environment_forces_do_not_change_the_answer(installer):
    assert check_of_foo(installer, 'demo-a<2\n', before=FORCED_COLOURS) == changes(('demo-a', '2.0', '1.0', True))


def test_the_error_of_the_installer_has_no_colour_codes_that_the_environment_forces(installer):
    _, answer = check_of_foo(installer, 'demo-a>5\n', before=FORCED_COLOURS)
    reason = answer['not_checked'][0]['reason']

    assert 'demo-a' in reason and '\x1b' not in reason


@pytest.mark.parametrize('installed, version, downgrade', [
    ('2.0', '1.0', True), ('1.0', '2.0', False), ('1.10', '1.9', True), ('1.9', '1.10', False), ('1.0', '1.0rc1', True),
    ('1.0rc1', '1.0', False), ('1.0', '1.0.post1', False), ('1!1.0', '2.0', True), ('2.0', None, False),
    ('2.0', 'not-a-version', False), ('not-a-version', '1.0', False),
])
def test_a_change_is_a_downgrade_only_when_its_version_is_known_and_lower_as_versions_compare(installed, version, downgrade):
    assert load_manager_util().version_changes({'demo': version}, {'demo': installed}) == [
        {'name': 'demo', 'installed': installed, 'version': version, 'downgrade': downgrade}]


INSTALLED_LATER = "manager_util.get_installed_packages()\nsubprocess.run(manager_util.make_pip_cmd(['install', %r]), check=True, capture_output=True)\n"


def test_a_package_whose_version_changed_after_the_packages_were_first_listed_is_compared_with_the_version_installed_now(pip_of_one_test):
    assert check_of_foo(pip_of_one_test, 'demo-a>2\n', before=INSTALLED_LATER % 'demo-a==1.0') == changes(('demo-a', '1.0', '3.0', False))


def test_a_package_that_was_installed_after_the_packages_were_first_listed_is_a_change(pip_of_one_test):
    assert check_of_foo(pip_of_one_test, 'demo-b>1\n', before=INSTALLED_LATER % 'demo-b==1.0') == changes(('demo-b', '1.0', '2.0', False))


def test_installed_packages_that_cannot_be_listed_are_an_error_of_the_server_and_not_an_empty_list(pip):
    answer = run(pip, '''
registry_api(download=archive_with('demo-a<2\\n'))
reload()
make_pip_cmd = manager_util.make_pip_cmd
manager_util.make_pip_cmd = lambda cmd: make_pip_cmd(['no-such-command'] if cmd == ['list'] else cmd)
try:
    emit(ask(FOO))
except subprocess.CalledProcessError as e:
    emit(f'the route raised {type(e).__name__}')
''')

    assert answer == 'the route raised CalledProcessError'


def test_a_request_without_a_selected_version_is_checked_for_the_latest_version():
    assert run(NO_INSTALLER, '''
registry_api(download=archive_with(None))
REGISTRY[0]['latest_version'] = {'version': '1.0.7'}
reload()
ask({'id': 'comfyui-foo', 'version': '1.0.1'})
emit(cnr_utils.requests.get.call_args.args[0].rsplit('/', 1)[1])
''') == 'install?version=1.0.7'


SOURCES = {
    'a registry version': "registry_api(download=archive_with('demo-a<2\\n'))\nreload()\nemit(ask(FOO))\n",
    'the nightly of a registry nodepack': "origin('ComfyUI-Foo', 'demo-a<2\\n')\nreload()\nemit(ask(NIGHTLY_OF_FOO))\n",
    'a nodepack of a channel': "origin('ComfyUI-Bar', 'demo-a<2\\n')\nreload()\nemit(ask(BAR))\n",
}


@pytest.mark.parametrize('source', SOURCES)
def test_the_requirements_are_those_of_the_nodepack_that_would_be_installed(pip, source):
    data = run(pip, SOURCES[source])

    assert (data['status'], data['answer']) == changes(('demo-a', '2.0', '1.0', True))


def cannot_link():
    with tempfile.TemporaryDirectory() as folder:
        try:
            os.symlink('to', os.path.join(folder, 'a-link'))
        except OSError:
            return True
    return False


LINK = pytest.mark.skipif(cannot_link(), reason='this process cannot create a link to a file')


UV_ON_ITS_OWN = '''
import uv
root, on_path = pathlib.Path(tmp), pathlib.Path(tmp) / 'a-folder-with-uv-alone'
on_path.mkdir()
os.symlink(uv.find_uv_bin(), on_path / 'uv')
for name in ('UV_PYTHON', 'VIRTUAL_ENV'):
    os.environ.pop(name, None)
os.environ['PATH'] = str(on_path)
for command in (['venv', '--python', sys.executable, str(root / '.venv')], ['pip', 'install', '--python', str(root / '.venv'), 'demo-a==2.0']):
    subprocess.run(['uv', *command], check=True, capture_output=True)
os.chdir(root)
manager_util.make_pip_cmd = lambda cmd: ['uv', 'pip'] + cmd
'''
ACTIVATED = '''
os.environ['VIRTUAL_ENV'] = str(root / '.venv')
os.chdir(tempfile.mkdtemp(prefix='the-folder-that-the-server-runs-in-'))
'''


@LINK
@pytest.mark.parametrize('activated', [False, True], ids=['no environment is activated', 'an environment is activated'])
def test_uv_that_is_run_on_its_own_is_asked_only_where_it_does_not_look_for_the_environment_itself(uv, activated):
    """`uv` that no Python of the environment runs looks for a `.venv` from the folder that it runs in, unless VIRTUAL_ENV names the environment."""
    pytest.importorskip('uv')
    status, answer = check_of_foo(uv, 'demo-a>2\ndemo-b\n', before=UV_ON_ITS_OWN + (ACTIVATED if activated else ''))

    assert lines_not_checked((status, answer)) == (([], changes(('demo-a', '2.0', '3.0', False))) if activated else (['demo-a>2', 'demo-b'], changes()))
    assert all('the folder of the install' in line['reason'] for line in answer['not_checked'])


@LINK
def test_a_requirements_file_that_links_into_a_submodule_is_read_at_the_commit_that_the_repository_pins(pip):
    data = run(pip, '''
pinned = committed(origins / 'a-submodule', {'requirements.txt': b'demo-a<2\\n'})
committed(origins / 'a-submodule', {'requirements.txt': b'demo-a>2\\n'})
origin('ComfyUI-Foo', submodule='https://github.com/example/a-submodule', pinned=pinned, link='sub/requirements.txt')
reload()
emit(ask(NIGHTLY_OF_FOO))
''')

    assert (data['status'], data['answer']) == changes(('demo-a', '2.0', '1.0', True))


@LINK
def test_a_requirements_file_that_links_to_a_file_that_the_repository_does_not_have_is_no_requirement_as_for_an_install():
    data = run(NO_INSTALLER, '''
origin('ComfyUI-Foo', link='a-file-that-is-not-there.txt')
reload()
emit(ask(NIGHTLY_OF_FOO))
''')

    assert (data['status'], data['answer']) == changes()


@LINK
def test_a_requirements_file_that_links_out_of_the_repository_is_not_read(pip):
    data = run(pip, '''
outside = pathlib.Path(tmp) / 'outside.txt'
outside.write_text('demo-a<2\\n')
origin('ComfyUI-Foo', link=str(outside))
reload()
emit(ask(NIGHTLY_OF_FOO))
''')

    assert (data['status'], data['answer']) == (422, 'requirements.txt is a link to a file outside the repository')


@LINK
def test_a_requirements_file_that_links_to_a_file_of_the_repository_is_checked(pip):
    data = run(pip, '''
origin('ComfyUI-Foo', 'demo-a<2\\n', link='pinned.txt')
reload()
emit(ask(NIGHTLY_OF_FOO))
''')

    assert (data['status'], data['answer']) == changes(('demo-a', '2.0', '1.0', True))


FAILURES = {
    'a download that fails': ("registry_api(download=refused)\nreload()\nemit(ask(FOO))\n", 'Connection refused'),
    'an archive that is not a ZIP': ("registry_api(download=block_page)\nreload()\nemit(ask(FOO))\n", 'comfyui-foo@1.0.1'),
    'a repository that cannot be cloned': ("reload()\nemit(ask(NIGHTLY_OF_FOO))\n", 'ComfyUI-Foo'),
    'a submodule that cannot be cloned': (
        "origin('ComfyUI-Foo', 'demo-a<2\\n', submodule='https://github.com/example/a-repository-that-is-gone')\nreload()\nemit(ask(NIGHTLY_OF_FOO))\n",
        'a-repository-that-is-gone'),
    'an address that an install does not clone': (
        "origin('ComfyUI-Foo', 'demo-a<2\\n')\nREGISTRY[0]['repository'] = str(origins / 'ComfyUI-Foo')\n"
        "config['allow_git_url_install'] = True\nreload()\nemit(ask(NIGHTLY_OF_FOO))\n", 'Invalid git url'),
}


@pytest.mark.parametrize('failure', FAILURES)
def test_a_check_that_cannot_be_made_is_answered_with_422_and_the_reason_as_text(failure):
    body, reason = FAILURES[failure]
    data = run(NO_INSTALLER, body)

    assert (data['status'], data['type']) == (422, 'text/plain')
    assert reason in data['answer']


def test_the_registry_is_asked_and_the_copy_is_fetched_outside_the_thread_that_serves_the_requests():
    """Both wait for the network, and the server answers no other request while its thread waits."""
    data = run(NO_INSTALLER, """
import threading
serving = threading.current_thread()
outside = {}
def told(what, function):
    def call(*args, **kwargs):
        outside[what] = threading.current_thread() is not serving
        return function(*args, **kwargs)
    return call
registry_api(download=told('the copy', archive_with(None)))
reload()
cnr_utils.requests.get = told('the registry', cnr_utils.requests.get)
emit([ask(FOO)['status'], outside])
""")

    assert data == [200, {'the registry': True, 'the copy': True}]


FAILS_AT_ONCE = {
    'a version that the registry does not have': (
        "cnr_utils.requests.get = Mock(return_value=SimpleNamespace(status_code=404))\nreload()\nemit(ask(FOO))\n", 'comfyui-foo@1.0.1'),
    'a nodepack that the registry does not list': (
        "reload()\nemit(ask({'id': 'comfyui-gone', 'version': '1.0.1', 'selected_version': 'latest'}))\n", 'comfyui-gone'),
    'a repository that no channel lists, with the flag': (
        "config['allow_git_url_install'] = True\nreload()\nemit(ask({**BAR, 'files': ['https://github.com/example/ComfyUI-Gone']}))\n", 'ComfyUI-Gone'),
    'a folder that is in the place of the install': (
        "registry_api(download=refused)\n(nodes / 'comfyui-foo').mkdir()\nreload()\nemit(ask(FOO))\n", 'Install path already exists'),
}


@pytest.mark.parametrize('failure', FAILS_AT_ONCE)
def test_a_request_that_the_install_fails_at_once_is_refused_with_the_reason_of_that_failure(failure):
    body, reason = FAILS_AT_ONCE[failure]
    data = run(NO_INSTALLER, body)

    assert (data['status'], data['type']) == (400, 'text/plain')
    assert reason in data['answer']


def test_a_flagged_version_is_refused_as_its_install_is_and_not_downloaded():
    answer, downloads, refusal = run(NO_INSTALLER, '''
registry_api(status='NodeVersionStatusFlagged')
reload()
emit([ask(FOO), core.manager_downloader.download_url.call_count, manager_util.FLAGGED_NODEPACK_INSTALL_ERROR])
''')

    assert (answer['status'], answer['answer'], downloads) == (400, refusal, 0)


def test_a_temporary_folder_that_cannot_be_removed_is_an_error_of_the_server_and_not_a_refusal():
    answer = run(NO_INSTALLER, '''
registry_api(download=archive_with(None))
reload()
manager_util.force_rmtree = Mock(side_effect=PermissionError(13, 'Permission denied', 'cm-dependency-changes-x'))
try:
    emit(ask(FOO))
except PermissionError as e:
    emit(f'the route raised {type(e).__name__}')
''')

    assert answer == 'the route raised PermissionError'


@pytest.mark.parametrize('body', [
    *SOURCES.values(), *(body for body, _ in FAILURES.values()),
    "registry_api(download=archive_with('demo-a>5\\n'))\nreload()\nemit(ask(FOO))\n",
], ids=[*SOURCES, *FAILURES, 'a line that cannot be resolved'])
def test_nothing_is_left_in_the_temporary_folder_or_in_custom_nodes_and_nothing_is_scheduled(pip, body):
    assert run(pip, body)['left'] == NOTHING_LEFT


ONLY_ASKS = {
    'a request that would replace the action': ('1.0.0', [('demo-a', '2.0', '1.0', True)]),
    'a request that would cancel the action and take the deletion of the folder back': ('1.0.1', []),
}


@pytest.mark.parametrize('installed, change', ONLY_ASKS.values(), ids=ONLY_ASKS)
def test_a_check_leaves_what_is_scheduled_for_the_nodepack(pip, installed, change):
    """An uninstall is scheduled and the deletion of the folder is put off. The queue would change both for the request; the check only asks."""
    before, answer, after = run(pip, f"""
pack('comfyui-foo', 'comfyui-foo', version={installed!r}, tracking=True)
registry_api(download=archive_with('demo-a<2\\n'))
reload()
core.request_reserved_action('comfyui-foo', manager.check_uninstall('comfyui-foo', False))
core.reserve_script('comfyui-foo', ['#LAZY-DELETE-NODEPACK', str(nodes / 'comfyui-foo')])
def scheduled():
    return [core.reserved_actions_view(), len(core.put_off_deletions())]
before = scheduled()
emit([before, ask(FOO), scheduled()])
""")

    assert before == [{'comfyui-foo': {'kind': 'uninstall', 'version': None}}, 1]
    assert (answer['status'], answer['answer']) == changes(*change)
    assert after == before


SECURITY_ERROR = 'A security error has occurred. Please check the terminal logs'
INSTALL, CHECK = '/manager/queue/install', '/customnode/dependency_changes'
PINNED = {'id': 'some-pack', 'version': '1.0.0', 'selected_version': '1.2.3', 'channel': 'default', 'mode': 'cache', 'ui_id': 'ui-1'}
NIGHTLY = {**PINNED, 'selected_version': 'nightly'}


def of_a_repository(url, pip=()):
    return {**PINNED, 'version': 'unknown', 'selected_version': 'unknown', 'files': [url], 'pip': list(pip)}


class CheckAskedFor(Exception):
    pass


class Plan(NamedTuple):
    """What check_install answers for a request that it does not refuse, as the route reads it."""
    kind: str
    params: dict
    result = True


def post(route, body, content_type='application/json', security_level='normal', listen='127.0.0.1',
         allow_git_url_install=False, has_system_user_api=True, nightly=None):
    source = (GLOB_DIR / 'manager_server.py').read_text(encoding='utf-8')
    wanted = {'is_loopback', 'is_dedicated_install_allowed', 'is_allowed_security_level', 'security_403_response',
              '_reject_non_json_content_type', 'get_risky_level', 'reservation_key', 'asks_for_an_enable', '_install_target', '_queue_node_install', 'dependency_changes'}
    nodes = [node for node in ast.parse(source).body
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted
             or isinstance(node, ast.Assign) and ast.unparse(node.targets[0]).startswith('SECURITY_MESSAGE_')]
    assert {node.name for node in nodes if not isinstance(node, ast.Assign)} == wanted
    for node in nodes:
        node.decorator_list = []
    queued = []

    async def get_data_by_mode(mode, filename, channel_url=None):
        return {'custom_nodes': [{'files': [LISTED], 'pip': ['listed-package']}]}

    async def get_git_install_url(node_id, version_spec, channel, mode):
        if channel != 'default':
            raise InvalidChannel(channel)
        if nightly is None:
            raise LookupError(f"Node '{node_id}@{version_spec}' not found in [{channel}, {mode}]")
        return nightly

    async def check_install(*args):
        return Plan('install', {})

    async def dependency_changes(plan):
        raise CheckAskedFor

    async def read():
        return body

    namespace = {
        'os': os, 'json': json, 'logging': logging, 'web': web, 'asyncio': asyncio, 'args': SimpleNamespace(listen=listen),
        'manager_migration': SimpleNamespace(has_system_user_api=lambda: has_system_user_api), 'manager_util': load_manager_util(),
        'task_queue': SimpleNamespace(put=queued.append),
        'core': SimpleNamespace(
            get_config=lambda: {'security_level': security_level, 'allow_git_url_install': allow_git_url_install},
            get_data_by_mode=get_data_by_mode, DEFAULT_CHANNEL='default', InvalidChannel=InvalidChannel, unknown_node_id=load_unknown_node_id(), Plan=Plan,
            unified_manager=SimpleNamespace(
                nightly_inactive_nodes={}, cnr_inactive_nodes={}, get_git_install_url=get_git_install_url,
                resolve_node_spec=lambda spec: (*spec.split('@'), True), check_install=check_install, dependency_changes=dependency_changes)),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(GLOB_DIR / 'manager_server.py'), 'exec'), namespace)
    namespace['is_local_mode'] = namespace['is_loopback'](listen)
    request = SimpleNamespace(content_type=content_type, json=read)
    handler = namespace['_queue_node_install'](request, 'install') if route == INSTALL else namespace['dependency_changes'](request)
    response = asyncio.run(handler)
    return (response.status, response.text), queued


REFUSALS = {
    'a content type that is not JSON': (PINNED, {'content_type': 'text/plain'}, (400, 'Invalid Content-Type for this endpoint. Use application/json.')),
    'security_level strong': (PINNED, {'security_level': 'strong'}, (403, '{"error": "security_level"}')),
    'an older ComfyUI': (PINNED, {'has_system_user_api': False}, (403, '{"error": "comfyui_outdated"}')),
    'a registry version that is selected as unknown': ({**PINNED, 'selected_version': 'unknown'}, {}, (400, 'Invalid installation request')),
    'a nightly that the nodepack does not provide': (NIGHTLY, {}, (404, "Following nodepack doesn't provide `nightly` version: some-pack")),
    'a nightly of a channel that is not allowed': ({**NIGHTLY, 'channel': 'https://example.invalid/channel'}, {'nightly': LISTED}, (404, InvalidChannel.reason)),
    'a nightly of a repository that no channel lists': (NIGHTLY, {'nightly': UNLISTED}, (404, SECURITY_ERROR)),
    'a repository that no channel lists': (of_a_repository(UNLISTED), {}, (404, SECURITY_ERROR)),
    'such a repository with the flag, on a listener that is not loopback': (
        of_a_repository(UNLISTED), {'allow_git_url_install': True, 'listen': '0.0.0.0'}, (404, SECURITY_ERROR)),
    'a pip package that no channel lists': (of_a_repository(LISTED, pip=['another-package']), {'allow_git_url_install': True}, (404, SECURITY_ERROR)),
}


@pytest.mark.parametrize('route', [INSTALL, CHECK])
@pytest.mark.parametrize('refusal', REFUSALS)
def test_a_request_that_the_install_route_refuses_is_refused_with_the_same_answer(refusal, route):
    body, setting, answer = REFUSALS[refusal]

    assert post(route, body, **setting) == (answer, [])


ALLOWED = {
    'a registry version': (PINNED, {}),
    'a nightly of a repository that a channel lists': (NIGHTLY, {'nightly': LISTED}),
    'a repository that a channel lists': (of_a_repository(LISTED, pip=['listed-package']), {}),
    'a repository that no channel lists, with the flag': (of_a_repository(UNLISTED), {'allow_git_url_install': True}),
}


@pytest.mark.parametrize('allowed', ALLOWED)
def test_a_request_that_the_install_route_queues_is_checked(allowed):
    body, setting = ALLOWED[allowed]

    (status, _), queued = post(INSTALL, body, **setting)
    assert (status, len(queued)) == (200, 1)
    with pytest.raises(CheckAskedFor):
        post(CHECK, body, **setting)
