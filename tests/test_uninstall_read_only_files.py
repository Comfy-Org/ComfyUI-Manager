import errno
import logging
import os
import platform
import shutil
import stat
import subprocess
import sys
import types

import pytest

from _install_flags_testutil import import_reader
from test_invalid_installation import FOO_URL, core, custom_nodes, reload  # noqa: F401
from test_version_switch_old_files import startup_functions


def unlink_of_windows(path, *, dir_fd=None, unlink=os.unlink):
    if not os.stat(path, dir_fd=dir_fd, follow_symlinks=False).st_mode & stat.S_IWRITE:
        raise PermissionError(errno.EACCES, 'Access is denied', str(path))
    unlink(path, dir_fd=dir_fd)


@pytest.fixture
def as_on_windows(monkeypatch):
    if platform.system() != 'Windows':
        monkeypatch.setattr(os, 'unlink', unlink_of_windows)
        monkeypatch.setattr(platform, 'system', lambda: 'Windows')


def a_clone(folder, url, tmp_path):
    origin = tmp_path / 'origin'
    origin.mkdir()
    (origin / '__init__.py').write_text('NODE_CLASS_MAPPINGS = {}\n')
    for args, cwd in ((['init', '-q'], origin), (['add', '.'], origin),
                      (['-c', 'user.name=test', '-c', 'user.email=test@example.invalid', '-c', 'commit.gpgsign=false',
                        'commit', '-q', '-m', 'x'], origin),
                      (['clone', '-q', '--no-local', str(origin), str(folder)], tmp_path),
                      (['remote', 'set-url', 'origin', url], folder)):
        subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True)
    return [x for x in folder.rglob('*') if x.is_file() and not x.stat().st_mode & 0o200]


def test_uninstall_of_a_nightly_deletes_its_clone_at_once(core, custom_nodes, monkeypatch, tmp_path, as_on_windows):  # noqa: F811
    startup_scripts = tmp_path / 'startup-scripts'
    monkeypatch.setattr(core.context, 'manager_startup_script_path', str(startup_scripts))
    folder = custom_nodes / 'comfyui-foo'
    assert a_clone(folder, FOO_URL, tmp_path), 'git left no read-only file in the clone'
    manager = reload(core)

    assert manager.unified_uninstall('comfyui-foo', False).result is True

    assert sorted(x.relative_to(custom_nodes).as_posix() for x in custom_nodes.rglob('*')) == []
    assert not (startup_scripts / 'install-scripts.txt').exists()
    reload(core)
    assert core.get_installed_node_packs() == {}


def test_the_deletion_scheduled_for_the_restart_deletes_a_clone(monkeypatch, tmp_path, as_on_windows):
    base = tmp_path / 'custom_nodes'
    folder = base / 'comfyui-foo'
    assert a_clone(folder, FOO_URL, tmp_path), 'git left no read-only file in the clone'
    (tmp_path / 'install-scripts.txt').write_text(repr(['comfyui-foo', '#LAZY-DELETE-NODEPACK', str(folder)]) + '\n')
    startup = startup_functions(lambda name, module: monkeypatch.setitem(sys.modules, name, module),
                                script_list_path=str(tmp_path / 'install-scripts.txt'), shutil=shutil,
                                folder_paths=types.SimpleNamespace(get_folder_paths=lambda name: [str(base)]))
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

    import_reader('glob').manager_util.force_rmtree(str(link))

    assert not os.path.lexists(link)
    assert [path.name for path in (tmp_path / 'clone').iterdir()] == ['__init__.py']


@pytest.mark.parametrize('folder_name, url, is_unknown, disabled', [
    ('ComfyUI-Bar', 'https://github.com/example/ComfyUI-Bar', True, 'ComfyUI-Bar'),
    ('comfyui-foo', FOO_URL, False, 'comfyui-foo@nightly'),
], ids=['a clone no list knows', 'a nightly'])
def test_the_first_disable_of_a_clone_moves_it_whole_into_the_disabled_folder(core, custom_nodes, monkeypatch, tmp_path, as_on_windows,  # noqa: F811
                                                                              folder_name, url, is_unknown, disabled):
    monkeypatch.setattr(core.context, 'manager_startup_script_path', str(tmp_path / 'startup-scripts'))
    folder = custom_nodes / folder_name
    assert a_clone(folder, url, tmp_path), 'git left no read-only file in the clone'
    manager = reload(core)
    assert not (custom_nodes / '.disabled').exists()

    assert manager.unified_disable(folder_name, is_unknown).result is True

    assert sorted(x.name for x in custom_nodes.iterdir()) == ['.disabled']
    assert sorted(x.name for x in (custom_nodes / '.disabled').iterdir()) == [disabled]
    assert (custom_nodes / '.disabled' / disabled / '.git').is_dir()
