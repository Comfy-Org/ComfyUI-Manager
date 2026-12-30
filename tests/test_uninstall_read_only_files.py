import errno
import inspect
import logging
import os
import platform
import shutil
import stat
import sys
import types

import pytest

from manager_test_utils import load_manager_util
from test_invalid_installation import run
from test_version_switch_old_files import startup_functions


def unlink_of_windows(path, *, dir_fd=None, unlink=os.unlink):
    if not os.stat(path, dir_fd=dir_fd, follow_symlinks=False).st_mode & stat.S_IWRITE:
        raise PermissionError(errno.EACCES, 'Access is denied', str(path))
    unlink(path, dir_fd=dir_fd)


CLONE = '''
import errno, os, platform, stat, subprocess

def a_clone(folder, url):
    origin = pathlib.Path(tmp) / 'origin'
    origin.mkdir()
    (origin / '__init__.py').write_text('NODE_CLASS_MAPPINGS = {}\\n')
    git = lambda *args, cwd: subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True)
    git('init', '-q', cwd=origin)
    git('add', '.', cwd=origin)
    git('-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'x', cwd=origin)
    git('clone', '-q', '--no-local', str(origin), str(folder), cwd=tmp)
    git('remote', 'set-url', 'origin', url, cwd=folder)
    return [x.relative_to(folder).as_posix() for x in folder.rglob('*') if x.is_file() and not x.stat().st_mode & 0o200]

def reserved():
    path = pathlib.Path(core.manager_startup_script_path) / 'install-scripts.txt'
    return [ast.literal_eval(line) for line in path.read_text().splitlines()] if path.exists() else []

''' + inspect.getsource(unlink_of_windows) + '''
def as_on_windows():
    if platform.system() != 'Windows':
        os.unlink = unlink_of_windows
        platform.system = lambda: 'Windows'
'''


@pytest.fixture
def as_on_windows(monkeypatch):
    if platform.system() != 'Windows':
        monkeypatch.setattr(os, 'unlink', unlink_of_windows)
        monkeypatch.setattr(platform, 'system', lambda: 'Windows')


def test_uninstall_of_a_nightly_deletes_its_clone_at_once():
    data = run(CLONE + '''
folder = nodes / 'comfyui-foo'
read_only = a_clone(folder, FOO_URL)
reload()
as_on_windows()
result = manager.unified_uninstall('comfyui-foo', False)
reload()
emit({'read_only': read_only, 'ok': result.result, 'exists': folder.exists(), 'reserved': reserved(),
      'installed': core.get_installed_node_packs()})
''')
    assert data['read_only'], 'git left no read-only file in the clone'
    assert data['ok'] is True
    assert data['exists'] is False
    assert data['reserved'] == []
    assert data['installed'] == {}


def test_the_deletion_scheduled_for_the_restart_deletes_a_clone(monkeypatch, tmp_path, as_on_windows):
    custom_nodes = tmp_path / 'custom_nodes'
    data = run(CLONE + f'''
folder = pathlib.Path({str(custom_nodes / 'comfyui-foo')!r})
emit({{'read_only': a_clone(folder, FOO_URL)}})
''')
    assert data['read_only'], 'git left no read-only file in the clone'
    folder = custom_nodes / 'comfyui-foo'
    (tmp_path / 'install-scripts.txt').write_text(repr(['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(folder)]) + '\n')
    startup = startup_functions(lambda name, module: monkeypatch.setitem(sys.modules, name, module),
                                script_list_path=str(tmp_path / 'install-scripts.txt'), shutil=shutil,
                                folder_paths=types.SimpleNamespace(get_folder_paths=lambda name: [str(custom_nodes)]))
    errors = []
    monkeypatch.setattr(logging, 'error', errors.append)

    startup['execute_startup_script']()

    assert errors == []
    assert not folder.exists()


def test_a_folder_that_is_a_link_is_removed_as_a_link_and_its_target_is_left(as_on_windows, tmp_path):
    (tmp_path / 'clone').mkdir()
    (tmp_path / 'clone' / '__init__.py').write_text('')
    link = tmp_path / 'comfyui-foo'
    try:
        link.symlink_to(tmp_path / 'clone', target_is_directory=True)
    except OSError:
        pytest.skip('this user cannot make a symbolic link')

    load_manager_util().force_rmtree(str(link))

    assert not os.path.lexists(link)
    assert [path.name for path in (tmp_path / 'clone').iterdir()] == ['__init__.py']


def test_the_first_disable_of_a_clone_moves_the_whole_clone_into_a_new_disabled_folder():
    data = run(CLONE + '''
folder = nodes / 'ComfyUI-Bar'
read_only = a_clone(folder, BAR_URL)
reload()
as_on_windows()
try:
    result = manager.unified_disable('ComfyUI-Bar', True)
    answer = [result.action, result.result]
except OSError as e:
    answer = [type(e).__name__, e.strerror]
emit({'read_only': read_only, 'answer': answer, 'left': listing(), 'whole': (nodes / '.disabled' / 'ComfyUI-Bar' / '__init__.py').exists()})
''')
    assert data['read_only'], 'git left no read-only file in the clone'
    assert {key: data[key] for key in ('answer', 'left', 'whole')} == {'answer': ['disable', True], 'left': ['.disabled/ComfyUI-Bar'], 'whole': True}


def test_a_move_of_a_clone_that_cannot_be_renamed_leaves_the_clone_where_it_was():
    data = run(CLONE + '''
folder = nodes / 'ComfyUI-Bar'
read_only = a_clone(folder, BAR_URL)
(nodes / '.disabled').mkdir()
reload()
as_on_windows()
rename = os.rename

def held(src, dst, *args, **kwargs):
    if os.fspath(src) == str(folder):
        raise PermissionError(13, 'Access is denied', os.fspath(src))
    return rename(src, dst, *args, **kwargs)

os.rename = held
try:
    result = manager.unified_disable('ComfyUI-Bar', True)
    answer = [result.action, result.result]
except OSError as e:
    answer = [type(e).__name__, e.strerror]
emit({'read_only': read_only, 'answer': answer, 'left': listing(), 'files': len([x for x in folder.rglob('*') if x.is_file()]),
      'before': len(read_only)})
''')
    assert data['read_only'], 'git left no read-only file in the clone'
    assert [data['answer'], data['left']] == [['PermissionError', 'Access is denied'], ['ComfyUI-Bar']]
