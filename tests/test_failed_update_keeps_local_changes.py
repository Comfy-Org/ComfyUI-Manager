import pytest

from test_check_update_server import ON_DISK, run
from test_reserved_actions_apply import APPLY

LOCAL_CHANGES = ON_DISK + APPLY + '''
import re, stat
with open(os.environ['GIT_CONFIG_GLOBAL'], 'a', encoding='utf-8') as config_of_git:
    config_of_git.write('[protocol "file"]\\n\\tallow = always\\n')

def git(path, *args):
    return subprocess.run(['git', *args], cwd=path, check=True, capture_output=True, text=True).stdout

def a_clone(name, commits_behind=1):
    url = origin(name, commits=2)
    git(nodes, 'clone', '-q', url, name)
    git(nodes / name, 'reset', '-q', '--hard', f'HEAD~{commits_behind}')
    return nodes / name

def an_older_stash_of_the_user(pack):
    (pack / '__init__.py').write_text('OLDER = True\\n')
    git(pack, 'stash', 'push', '-q', '-m', 'older work')

def change(pack):
    (pack / '__init__.py').write_text('VERSION = 1\\nMINE = True\\n')

def update(pack):
    # the request schedules the update, and the start carries it out
    reload()
    asked = ended(('update', ('row', pack.name, 'unknown')))['row']
    reserved = core.read_reserved_actions(str(pathlib.Path(core.manager_startup_script_path) / core.RESERVED_ACTIONS_FILE))
    return [asked, apply(*reserved)['results'][pack.name]['status']]

def seen(pack):
    return {'file': (pack / '__init__.py').read_text(), 'commit': git(pack, 'log', '-1', '--format=%s').strip(),
            'stashes': [re.sub(' [0-9a-f]{7,} ', ' ', stash) for stash in git(pack, 'stash', 'list', '--format=%gs').splitlines()]}
'''

WHERE = pytest.mark.parametrize('where', ['', "core.platform.system = lambda: 'Windows'\n"], ids=['in the server process', 'in the git helper'])
FAILED = ['success', 'error']
GIVEN_BACK = {'update': FAILED, 'file': 'VERSION = 1\nMINE = True\n', 'commit': 'version 1', 'stashes': []}


@WHERE
def test_an_update_that_fails_before_the_pull_gives_the_local_changes_back(where):
    data = run(LOCAL_CHANGES + where + '''
pack = a_clone('zz-pack')
git(pack, 'branch', '--unset-upstream')
an_older_stash_of_the_user(pack)
change(pack)
emit({'update': update(pack), **seen(pack)})
''')
    assert data == {**GIVEN_BACK, 'stashes': ['On main: older work']}


@WHERE
def test_an_update_that_fails_in_the_pull_gives_the_local_changes_back(where):
    data = run(LOCAL_CHANGES + where + '''
pack = a_clone('zz-pack')
upstream = origins / 'zz-pack'
(upstream / 'data').mkdir()
(upstream / 'data/table.txt').write_text('1\\n')
git(upstream, 'add', '.')
git(upstream, 'commit', '-q', '-m', 'version 3')
(pack / 'data').mkdir()
(pack / 'data').chmod(stat.S_IRUSR | stat.S_IXUSR)
change(pack)
try:
    (pack / 'data/probe').touch()
except PermissionError:
    emit({'update': update(pack), **seen(pack)})
else:
    emit('a folder can be written here whatever its mode, as by root or on Windows')
''')
    if isinstance(data, str):
        pytest.skip(data)
    assert data == GIVEN_BACK


HALFWAY = pytest.mark.parametrize('changed', ['change(pack)', ''], ids=['a nodepack with local changes', 'a nodepack without local changes'])


@WHERE
@HALFWAY
def test_a_pull_that_stops_halfway_leaves_the_files_as_they_were(where, changed):
    data = run(LOCAL_CHANGES + where + f'''
pack = a_clone('zz-pack')
upstream = origins / 'zz-pack'
(upstream / '__init__.py').write_text('VERSION = 3\\n')
for added in ('data/table.txt', 'extra/deep/module.py'):
    (upstream / added).parent.mkdir(parents=True)
    (upstream / added).write_text('NEW = True\\n')
git(upstream, 'add', '.')
git(upstream, 'commit', '-q', '-m', 'version 3')
(pack / 'data').mkdir()
(pack / 'data').chmod(stat.S_IRUSR | stat.S_IXUSR)
(pack / 'notes.txt').write_text('of the user\\n')
{changed}
before = (pack / '__init__.py').read_text()
try:
    (pack / 'data/probe').touch()
except PermissionError:
    result = update(pack)
    emit({{'update': result, **seen(pack), 'file as before': (pack / '__init__.py').read_text() == before,
          'on disk': sorted(p.relative_to(pack).as_posix() for p in pack.rglob('*') if '.git' not in p.parts)}})
else:
    emit('a folder can be written here whatever its mode, as by root or on Windows')
''')
    if isinstance(data, str):
        pytest.skip(data)
    assert {key: data[key] for key in ('update', 'commit', 'stashes', 'file as before', 'on disk')} == {
        'update': FAILED, 'commit': 'version 1', 'stashes': [], 'file as before': True, 'on disk': ['__init__.py', 'data', 'notes.txt']}


@WHERE
def test_an_update_that_fails_after_the_pull_gives_the_local_changes_back(where):
    data = run(LOCAL_CHANGES + where + '''
pack = a_clone('zz-pack')
upstream = origins / 'zz-pack'
(upstream / '.gitmodules').write_text(f'[submodule "library"]\\n\\tpath = library\\n\\turl = {(origins / "gone").as_posix()}\\n')
git(upstream, 'add', '.gitmodules')
git(upstream, 'update-index', '--add', '--cacheinfo', '160000,' + git(upstream, 'rev-parse', 'HEAD').strip() + ',library')
git(upstream, 'commit', '-q', '-m', 'a library that cannot be cloned')
change(pack)
emit({'update': update(pack), **seen(pack)})
''')
    assert data == GIVEN_BACK


@WHERE
def test_a_failed_update_gives_back_a_staged_change_as_staged(where):
    data = run(LOCAL_CHANGES + where + '''
pack = a_clone('zz-pack')
git(pack, 'branch', '--unset-upstream')
(pack / '__init__.py').write_text('VERSION = 1\\nSTAGED = True\\n')
git(pack, 'add', '__init__.py')
change(pack)
emit({'update': update(pack), **seen(pack), 'staged': git(pack, 'show', ':__init__.py')})
''')
    assert data == {**GIVEN_BACK, 'staged': 'VERSION = 1\nSTAGED = True\n'}


@WHERE
def test_an_update_that_succeeds_leaves_the_local_changes_in_the_stash(where):
    data = run(LOCAL_CHANGES + where + '''
pack = a_clone('zz-pack')
change(pack)
emit({'update': update(pack), **seen(pack)})
''')
    assert data == {'update': ['success', 'success'], 'file': 'VERSION = 2\n', 'commit': 'version 2', 'stashes': ['WIP on main: version 1']}


def test_an_update_with_nothing_to_do_leaves_the_local_changes_in_the_file():
    data = run(LOCAL_CHANGES + '''
pack = a_clone('zz-pack', commits_behind=0)
(pack / '__init__.py').write_text('VERSION = 2\\nMINE = True\\n')
emit({'update': update(pack), **seen(pack)})
''')
    assert data == {'update': ['success', 'skip'], 'file': 'VERSION = 2\nMINE = True\n', 'commit': 'version 2', 'stashes': []}


@WHERE
@pytest.mark.parametrize('change', ['', "git(pack / 'library', 'checkout', '-q', 'HEAD~1')"],
                         ids=['a clean nodepack', 'a nodepack whose only change is the commit of a submodule'])
def test_a_failed_update_that_stashed_nothing_leaves_an_older_stash_of_the_user_alone(where, change):
    data = run(LOCAL_CHANGES + where + f'''
library = origin('zz-library', commits=2)
origin('zz-pack')
upstream = origins / 'zz-pack'
git(upstream, 'submodule', 'add', '-q', library, 'library')
git(upstream, 'commit', '-q', '-m', 'a library')
git(nodes, 'clone', '-q', '--recursive', 'https://github.com/example/zz-pack')
pack = nodes / 'zz-pack'
(upstream / '__init__.py').write_text('VERSION = 2\\n')
git(upstream, 'commit', '-q', '-a', '-m', 'version 2')
git(pack, 'branch', '--unset-upstream')
an_older_stash_of_the_user(pack)
{change}
emit({{'update': update(pack), **seen(pack)}})
''')
    assert data == {'update': FAILED, 'file': 'VERSION = 1\n', 'commit': 'a library', 'stashes': ['On main: older work']}


def test_local_changes_that_cannot_be_given_back_stay_in_the_stash_and_the_failure_says_so():
    data = run(LOCAL_CHANGES + '''
def a_detached_clone_whose_change_does_not_fit_its_branch(name):
    pack = a_clone(name, commits_behind=0)
    git(pack, 'checkout', '-q', '--detach', 'HEAD~1')
    git(pack, 'branch', '--unset-upstream', 'main')
    (pack / '__init__.py').write_text('MINE = True\\n')
    return pack

pack, other = a_detached_clone_whose_change_does_not_fit_its_branch('zz-pack'), a_detached_clone_whose_change_does_not_fit_its_branch('zz-other')
try:
    core.git_pull(str(pack))
except Exception as e:
    error = str(e)
helper = subprocess.run([sys.executable, core.git_script_path, '--pull', str(other)], env=core.get_script_env(), cwd=nodes,
                        capture_output=True, text=True)
emit({'in the server process': [error.endswith(f" / The local changes are in the git stash of '{pack}'"), seen(pack)],
      'in the git helper': [helper.returncode, f"[ComfyUI-Manager] The local changes are in the git stash of '{other}'" in helper.stdout.splitlines(), seen(other)]})
''')
    in_the_stash = {'file': 'VERSION = 2\n', 'commit': 'version 2', 'stashes': ['WIP on (no branch): version 1']}
    assert data == {'in the server process': [True, in_the_stash], 'in the git helper': [1, True, in_the_stash]}
