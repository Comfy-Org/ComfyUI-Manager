"""
description:
    `manager_core` contains the core implementation of the management functions in ComfyUI-Manager.
"""

import ast
import asyncio
import json
import logging
import os
import sys
import subprocess
import re
import shutil
import configparser
import platform
import tempfile
import threading
from datetime import datetime, timezone
from typing import NamedTuple

import git
from git.remote import RemoteProgress
from urllib.parse import unquote, urlparse
from tqdm.auto import tqdm
import time
import yaml
import zipfile
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
import toml

orig_print = print

import rich
from rich.console import Console
from rich.markup import escape
from packaging import version

import uuid

glob_path = os.path.join(os.path.dirname(__file__))  # ComfyUI-Manager/glob
sys.path.append(glob_path)

import cm_global
import cnr_utils
import manager_util
import git_utils
import manager_downloader
import manager_migration
from node_package import InstalledNodePackage, InvalidInstallation, is_link


def print(*objects, sep=" ", end="\n", file=None, style=None):
    console = rich.get_console() if file is None else Console(file=file)
    console.print(*objects, sep=sep, end=end, style=style, highlight=style is None, markup=False, emoji=False, soft_wrap=True)


version_code = [3, 47]
version_str = f"V{version_code[0]}.{version_code[1]}" + (f'.{version_code[2]}' if len(version_code) > 2 else '')


DEFAULT_CHANNEL = "https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main"
DEFAULT_CHANNEL_URLS = {"https://raw.githubusercontent.com/Comfy-Org/ComfyUI-Manager/main", "https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main"}


default_custom_nodes_path = None


class InvalidChannel(Exception):
    def __init__(self, channel, reason='The channel is not allowed. A channel has to be in `channels.list`.'):
        self.channel = channel
        self.reason = reason
        super().__init__(reason)

def get_default_custom_nodes_path():
    global default_custom_nodes_path
    if default_custom_nodes_path is None:
        try:
            import folder_paths
            default_custom_nodes_path = folder_paths.get_folder_paths("custom_nodes")[0]
        except:
            default_custom_nodes_path = os.path.abspath(os.path.join(manager_util.comfyui_manager_path, '..'))

    return default_custom_nodes_path


def get_custom_nodes_paths():
        try:
            import folder_paths
            return folder_paths.get_folder_paths("custom_nodes")
        except:
            custom_nodes_path = os.path.abspath(os.path.join(manager_util.comfyui_manager_path, '..'))
            return [custom_nodes_path]


def get_comfyui_tag():
    try:
        repo = git.Repo(comfy_path)
        return repo.git.describe('--tags')
    except:
        return None


def get_current_comfyui_ver():
    """
    Extract version from pyproject.toml
    """
    toml_path = os.path.join(comfy_path, 'pyproject.toml')
    if not os.path.exists(toml_path):
        return None
    else:
        try:
            with open(toml_path, "r", encoding="utf-8") as f:
                data = toml.load(f)

                project = data.get('project', {})
                return project.get('version')
        except:
            return None


def get_script_env():
    new_env = os.environ.copy()
    # the scripts run the git that this process runs, which `git_exe` can name: GitPython reads this when it is imported
    new_env['GIT_PYTHON_GIT_EXECUTABLE'] = git.Git.GIT_PYTHON_GIT_EXECUTABLE

    if 'COMFYUI_PATH' not in new_env:
        new_env['COMFYUI_PATH'] = comfy_path

    if 'COMFYUI_FOLDERS_BASE_PATH' not in new_env:
        new_env['COMFYUI_FOLDERS_BASE_PATH'] = comfy_path

    return new_env


def setup_git_executable():
    git_exe = get_config()['git_exe']

    if git_exe == '':
        return

    if not manager_migration.has_system_user_api():
        logging.warning("[ComfyUI-Manager] `git_exe` is not used, because this ComfyUI does not keep the configuration file in a protected directory.")
        return

    path = manager_util.find_git_executable(git_exe)
    if path is None:
        logging.error(f"[ComfyUI-Manager] `git_exe = {git_exe}` is not a working git executable. The default git is used.")
    else:
        git.refresh(path)


def extract_base_custom_nodes_dir(x:str):
    if os.path.dirname(x).endswith('.disabled'):
        return os.path.dirname(os.path.dirname(x))
    elif x.endswith('.disabled'):
        return os.path.dirname(x)
    else:
        return os.path.dirname(x)


REINSTALL_HOLDING_PLACE = '.reinstall'
REINSTALL_ARCHIVE = '.archived'


def check_invalid_nodes():
    if unified_manager.invalid_installations:
        print("\n-------------------- ComfyUI-Manager invalid nodes notice ----------------")
        print("\nNodes requiring reinstallation have been detected:\nThese nodepacks were not installed through ComfyUI-Manager, or their installation is damaged, so the Manager cannot update them.\nReinstalling one in the Manager deletes its folder and installs the nodepack again.\n")

        for x in unified_manager.invalid_installations_snapshot():
            print(f"{x.fullpath} (nodepack: {unified_manager.invalid_pack_id(x)})")

        print("\n---------------------------------------------------------------------------\n")

    held = held_folders()
    if held:
        print("\n-------------------- ComfyUI-Manager unfinished reinstall notice ---------")
        print("\nA reinstall set these nodepack folders aside, and either did not finish or could not delete them.\nTo get one back, stop ComfyUI and move it into custom_nodes, in place of what the reinstall left there. Otherwise delete it.\n")

        for x in held:
            print(x)

        print("\n---------------------------------------------------------------------------\n")


def disabled_subfolder(custom_nodes_path, name):
    return os.path.join(custom_nodes_path, '.disabled', name)


def held_folders():
    found = []
    for custom_nodes_path in get_custom_nodes_paths():
        holding = disabled_subfolder(custom_nodes_path, REINSTALL_HOLDING_PLACE)
        for place in sorted(os.listdir(holding)) if os.path.isdir(holding) else []:
            place = os.path.join(holding, place)
            if os.path.isdir(place):
                found.extend(os.path.join(place, x) for x in sorted(os.listdir(place)))

    return found


# read env vars
comfy_path: str = os.environ.get('COMFYUI_PATH')
comfy_base_path = os.environ.get('COMFYUI_FOLDERS_BASE_PATH')

if comfy_path is None:
    try:
        import folder_paths
        comfy_path = os.path.join(os.path.dirname(folder_paths.__file__))
    except:
        comfy_path = os.path.abspath(os.path.join(manager_util.comfyui_manager_path, '..', '..'))

if comfy_base_path is None:
    comfy_base_path = comfy_path


channel_list_template_path = os.path.join(manager_util.comfyui_manager_path, 'channels.list.template')
git_script_path = os.path.join(manager_util.comfyui_manager_path, "git_helper.py")

manager_files_path = None
manager_config_path = None
manager_channel_list_path = None
manager_startup_script_path:str = None
manager_snapshot_path = None
manager_pip_overrides_path = None
manager_pip_blacklist_path = None
manager_components_path = None

RESERVED_ACTIONS_FILE = "reserved-actions.json"
RESERVED_ACTIONS_UNREADABLE_FILE = "reserved-actions.unreadable.json"
RESERVED_ACTIONS_RESULT_FILE = "reserved-actions-result.json"
RESERVED_ACTION_PARAMS = {
    'install': ('id', 'version', 'channel', 'mode', 'repo_url', 'skip_post_install'),
    'reinstall': ('id', 'version', 'channel', 'mode', 'repo_url'),
    'enable': ('id', 'version'),
    'update': ('id', 'version'),
    'fix': ('id', 'version'),
    'uninstall': ('id', 'is_unknown'),
    'disable': ('id', 'is_unknown'),
    'update-comfyui': ('stable',),
    'switch-comfyui': ('version',),
}
COMFYUI_KEY = '/comfyui'

reserved_actions = {}
reserved_actions_lock = threading.Lock()
reserved_actions_file_state = None
reserved_actions_read_error = None


class Plan(NamedTuple):
    kind: str
    params: dict
    found: object = None
    result = True


def file_state(path):
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def write_atomically(path, write, **open_args):
    fd, temp_path = tempfile.mkstemp(dir=os.path.dirname(path), prefix=os.path.basename(path), suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', **open_args) as file:
            write(file)
        if os.path.exists(path):
            shutil.copymode(path, temp_path)
        os.replace(temp_path, path)
    except BaseException:
        os.remove(temp_path)
        raise


def write_json_atomically(path, data):
    write_atomically(path, lambda file: json.dump(data, file, indent=4))


def read_reserved_actions(path):
    with open(path, encoding="utf-8") as file:
        data = json.load(file)

    if data.get('version') != 1:
        raise ValueError(f"unknown version of '{path}': {data.get('version')}")

    actions = [(x['key'], x['kind'], x['params']) for x in data['actions']]
    for key, kind, params in actions:
        if kind not in RESERVED_ACTION_PARAMS:
            raise ValueError(f"unknown kind of the reserved action of '{key}': {kind}")
        needed = ('url', 'version') if kind == 'install' and isinstance(params, dict) and 'url' in params else RESERVED_ACTION_PARAMS[kind]
        if not isinstance(params, dict) or any(x not in params for x in needed):
            raise ValueError(f"the reserved {kind} of '{key}' lacks what it needs: {', '.join(needed)}")

    return actions


def load_reserved_actions():
    global reserved_actions_file_state, reserved_actions_read_error
    path = os.path.join(manager_startup_script_path, RESERVED_ACTIONS_FILE)
    reserved_actions.clear()
    reserved_actions_file_state = file_state(path)
    error, reserved_actions_read_error = reserved_actions_read_error, None
    if reserved_actions_file_state is None:
        return

    try:
        for key, kind, params in read_reserved_actions(path):
            reserved_actions[key] = {'kind': kind, 'params': params}
    except Exception as e:
        reserved_actions.clear()
        reserved_actions_read_error = e
        if str(e) != str(error):
            logging.error(f"[ComfyUI-Manager] The reserved actions in '{path}' could not be read, so the next start sets them aside: {e}")


def follow_reserved_actions_file():
    if file_state(os.path.join(manager_startup_script_path, RESERVED_ACTIONS_FILE)) != reserved_actions_file_state or reserved_actions_read_error is not None:
        load_reserved_actions()


def refuse_to_write_over_unreadable_reserved_actions():
    if reserved_actions_read_error is not None:
        raise ValueError(f"The scheduled actions in '{RESERVED_ACTIONS_FILE}' cannot be read, so nothing is scheduled or canceled until the next start sets them aside: {reserved_actions_read_error}")


def set_aside_reserved_actions(path):
    os.replace(path, os.path.join(os.path.dirname(path), RESERVED_ACTIONS_UNREADABLE_FILE))
    return RESERVED_ACTIONS_UNREADABLE_FILE


def write_reserved_actions_result(results, unreadable=None):
    write_json_atomically(os.path.join(manager_files_path, RESERVED_ACTIONS_RESULT_FILE),
                          {'applied_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'results': results,
                           **({'unreadable': unreadable} if unreadable else {})})


def save_reserved_actions(before):
    global reserved_actions_file_state
    path = os.path.join(manager_startup_script_path, RESERVED_ACTIONS_FILE)
    try:
        if reserved_actions:
            write_json_atomically(path, {'version': 1, 'actions': [{'key': key, **action} for key, action in reserved_actions.items()]})
        elif os.path.exists(path):
            os.remove(path)
    except BaseException:
        reserved_actions.clear()
        reserved_actions.update(before)
        raise
    reserved_actions_file_state = file_state(path)


def request_reserved_action(key, outcome, keep_scheduled=False):
    with reserved_actions_lock:
        follow_reserved_actions_file()
        refuse_to_write_over_unreadable_reserved_actions()
        if keep_scheduled and key in reserved_actions:
            return {}
        before = dict(reserved_actions)
        if isinstance(outcome, Plan):
            reserved_actions.pop(key, None)
            reserved_actions[key] = {'kind': outcome.kind, 'params': outcome.params}
            change = {'scheduled': outcome.kind}
        elif outcome.result and key in reserved_actions:
            change = {'canceled': reserved_actions.pop(key)['kind']}
        else:
            return {}
        save_reserved_actions(before)
        return change


def reserved_action(key):
    with reserved_actions_lock:
        follow_reserved_actions_file()
        return reserved_actions.get(key)


def cancel_reserved_action(key, action):
    with reserved_actions_lock:
        follow_reserved_actions_file()
        refuse_to_write_over_unreadable_reserved_actions()
        if reserved_actions.get(key) != action:
            return False
        before = dict(reserved_actions)
        del reserved_actions[key]
        save_reserved_actions(before)
        return True


def read_last_apply():
    path = os.path.join(manager_files_path, RESERVED_ACTIONS_RESULT_FILE)
    if not os.path.exists(path):
        return {}, None, None

    try:
        with open(path, encoding='utf-8') as file:
            applied = json.load(file)
        if not (isinstance(applied, dict) and isinstance(applied.get('results'), dict) and isinstance(applied.get('applied_at'), str)):
            raise ValueError('it is not a results file')
    except (OSError, ValueError) as e:
        logging.error(f"[ComfyUI-Manager] '{path}' could not be read ({e}), so the results of the last start are not shown.")
        return {}, None, None

    return applied['results'], applied['applied_at'], applied.get('unreadable')


def reserved_target_version(kind, params):
    return params['version'] if kind in ('install', 'reinstall', 'enable', 'switch-comfyui') else None


def reserved_actions_view():
    with reserved_actions_lock:
        follow_reserved_actions_file()
        return {key: {'kind': x['kind'], 'version': reserved_target_version(x['kind'], x['params'])} for key, x in reserved_actions.items()}


async def apply_reserved_action(kind, params):
    if kind == 'install' and 'url' in params:
        return await gitclone_install(params['url'])
    elif kind == 'install':
        return await unified_manager.install_by_id(params['id'], params['version'], params['channel'], params['mode'],
                                                   return_postinstall=params['skip_post_install'], repo_url=params['repo_url'])
    elif kind == 'reinstall':
        return await unified_manager.reinstall_by_id(params['id'], params['version'], params['channel'], params['mode'], repo_url=params['repo_url'])
    elif kind == 'enable':
        return unified_manager.unified_enable(params['id'], params['version'])
    elif kind == 'update':
        return unified_manager.unified_update(params['id'], params['version'])
    elif kind == 'fix':
        return unified_manager.unified_fix(params['id'], params['version'])
    elif kind == 'uninstall':
        return unified_manager.unified_uninstall(params['id'], params['is_unknown'])
    elif kind == 'update-comfyui':
        return update_comfyui(params['stable'])
    elif kind == 'switch-comfyui':
        return switch_comfyui(params['version'], params.get('from'))
    else:
        return unified_manager.unified_disable(params['id'], params['is_unknown'])


def update_user_directory(user_dir):
    global manager_files_path
    global manager_config_path
    global manager_channel_list_path
    global manager_startup_script_path
    global manager_snapshot_path
    global manager_pip_overrides_path
    global manager_pip_blacklist_path
    global manager_components_path

    manager_files_path = manager_migration.get_manager_path(user_dir)
    if not os.path.exists(manager_files_path):
        os.makedirs(manager_files_path)
    manager_migration.run_migration_checks(user_dir, manager_files_path)

    manager_snapshot_path = os.path.join(manager_files_path, "snapshots")
    if not os.path.exists(manager_snapshot_path):
        os.makedirs(manager_snapshot_path)

    manager_startup_script_path = os.path.join(manager_files_path, "startup-scripts")
    if not os.path.exists(manager_startup_script_path):
        os.makedirs(manager_startup_script_path)

    manager_config_path = os.path.join(manager_files_path, 'config.ini')
    manager_channel_list_path = os.path.join(manager_files_path, 'channels.list')
    manager_pip_overrides_path = os.path.join(manager_files_path, "pip_overrides.json")
    manager_pip_blacklist_path = os.path.join(manager_files_path, "pip_blacklist.list")
    manager_components_path = os.path.join(manager_files_path, "components")
    manager_util.cache_dir = os.path.join(manager_files_path, "cache")

    if not os.path.exists(manager_util.cache_dir):
        os.makedirs(manager_util.cache_dir)

    with reserved_actions_lock:
        load_reserved_actions()

try:
    import folder_paths
    update_user_directory(folder_paths.get_user_directory())

except Exception:
    # fallback:
    # This case is only possible when running with cm-cli, and in practice, this case is not actually used.
    update_user_directory(os.path.abspath(manager_util.comfyui_manager_path))


cached_config = None
js_path = None

comfy_ui_required_revision = 1930
comfy_ui_required_commit_datetime = datetime(2024, 1, 24, 0, 0, 0)

comfy_ui_revision = "Unknown"
comfy_ui_commit_datetime = datetime(1900, 1, 1, 0, 0, 0)

channel_dict = None
valid_channels = {'default', 'local'}
channel_list = None


def is_blacklisted(name):
    return manager_util.pip_block_reason(name, cm_global.pip_blacklist, cm_global.pip_downgrade_blacklist) is not None


def normalize_channel_url(url):
    return DEFAULT_CHANNEL if url in DEFAULT_CHANNEL_URLS else url


def normalize_channel(channel):
    if channel == 'local':
        return channel
    elif channel is None:
        return None
    elif channel.startswith('https://'):
        return normalize_channel_url(channel)
    elif channel.startswith('http://') and get_config()['http_channel_enabled'] == True:
        return channel
    elif channel.startswith('\\\\') or os.path.isabs(channel):
        network_mode = get_config()['network_mode']
        if network_mode == 'private':
            return channel
        for name, url in get_channel_dict().items():
            if url == channel:
                raise InvalidChannel(channel, f"The channel '{name}' is a folder, and a folder is allowed as a channel only with `network_mode = private`. The current network_mode is `{network_mode}`.")

    tmp_dict = get_channel_dict()
    channel_url = tmp_dict.get(channel)
    if channel_url:
        return channel_url

    raise InvalidChannel(channel)


class ManagedResult:
    def __init__(self, action):
        self.action = action
        self.items = []
        self.result = True
        self.to_path = None
        self.msg = None
        self.reason = None
        self.not_checked = []
        self.target = None
        self.postinstall = lambda: True
        self.ver = None
        self.kept_folders = []
        self.deletions_put_off = []

    def append(self, item):
        self.items.append(item)

    def fail(self, msg, reason=None):
        self.result = False
        self.msg = msg
        self.reason = msg if reason is None else reason
        return self

    def with_target(self, target):
        self.target = target
        return self

    def with_msg(self, msg):
        self.msg = msg
        return self

    def with_postinstall(self, postinstall):
        self.postinstall = postinstall
        return self

    def with_ver(self, ver):
        self.ver = ver
        return self

    def keeping(self, folders):
        self.kept_folders = list(folders)
        return self


class NormalizedKeyDict:
    def __init__(self):
        self._store = {}
        self._key_map = {}

    def _normalize_key(self, key):
        if isinstance(key, str):
            return key.strip().lower()
        return key

    def __setitem__(self, key, value):
        norm_key = self._normalize_key(key)
        self._key_map[norm_key] = key
        self._store[key] = value

    def __getitem__(self, key):
        norm_key = self._normalize_key(key)
        original_key = self._key_map[norm_key]
        return self._store[original_key]

    def __delitem__(self, key):
        norm_key = self._normalize_key(key)
        original_key = self._key_map.pop(norm_key)
        del self._store[original_key]

    def __contains__(self, key):
        return self._normalize_key(key) in self._key_map

    def get(self, key, default=None):
        return self[key] if key in self else default

    def setdefault(self, key, default=None):
        if key in self:
            return self[key]
        self[key] = default
        return default

    def pop(self, key, default=None):
        if key in self:
            val = self[key]
            del self[key]
            return val
        if default is not None:
            return default
        raise KeyError(key)

    def keys(self):
        return self._store.keys()

    def values(self):
        return self._store.values()

    def items(self):
        return self._store.items()

    def __iter__(self):
        return iter(self._store)

    def __len__(self):
        return len(self._store)

    def __repr__(self):
        return repr(self._store)

    def to_dict(self):
        return dict(self._store)


class UnifiedManager:
    def __init__(self):
        self.installed_node_packages: dict[str, InstalledNodePackage] = {}

        self.cnr_inactive_nodes = NormalizedKeyDict()       # node_id -> node_version -> fullpath
        self.nightly_inactive_nodes = NormalizedKeyDict()   # node_id -> fullpath
        self.unknown_inactive_nodes = {}                    # node_id -> repo url * fullpath
        self.active_nodes = NormalizedKeyDict()             # node_id -> node_version * fullpath
        self.unknown_active_nodes = {}                      # node_id -> repo url * fullpath
        self.invalid_installations = {}
        self.cnr_map = NormalizedKeyDict()                  # node_id -> cnr info
        self.repo_cnr_map = {}                              # repo_url -> cnr info
        self.custom_node_map_cache = {}                     # (channel, mode) -> augmented custom node list json
        self.processed_install = set()

    def get_module_name(self, x):
        info = self.active_nodes.get(x)
        if info is None:
            for url, fullpath in self.unknown_active_nodes.values():
                if url == x:
                    return os.path.basename(fullpath)
        else:
            return os.path.basename(info[1])

        return None

    def get_cnr_by_repo(self, url):
        return self.repo_cnr_map.get(git_utils.normalize_url(url))

    def resolve_unspecified_version(self, node_name, guess_mode=None):
        if guess_mode == 'active':
            # priority:
            # 1. CNR/nightly active nodes
            # 2. unknown
            # 3. Fail

            if node_name in self.cnr_map:
                version_spec = self.get_from_cnr_active_nodes(node_name)

                if version_spec is None:
                    if node_name in self.unknown_active_nodes:
                        version_spec = "unknown"
                    else:
                        return None

            elif node_name in self.unknown_active_nodes:
                version_spec = "unknown"
            else:
                return None

        elif guess_mode == 'inactive':
            # priority:
            # 1. CNR latest in inactive
            # 2. nightly
            # 3. unknown
            # 4. Fail

            if node_name in self.cnr_map:
                latest = self.get_from_cnr_inactive_nodes(node_name)

                if latest is not None:
                    version_spec = str(latest[0])
                elif node_name in self.nightly_inactive_nodes:
                    version_spec = "nightly"
                elif node_name in self.unknown_inactive_nodes:
                    version_spec = "unknown"
                else:
                    return None

            elif node_name in self.unknown_inactive_nodes:
                version_spec = "unknown"
            else:
                return None

        else:
            # priority:
            # 1. CNR latest in world
            # 2. unknown

            if node_name in self.cnr_map:
                version_spec = self.cnr_map[node_name]['latest_version']['version']
            else:
                version_spec = "unknown"

        return version_spec

    def resolve_node_spec(self, node_name, guess_mode=None):
        """
        resolve to 'node_name, version_spec' from version string

        version string:
            node_name@latest
            node_name@nightly
            node_name@unknown
            node_name@<version>
            node_name

        if guess_mode is 'active' or 'inactive'
            return can be 'None' based on state check
        otherwise
            return 'unknown' version when failed to guess
        """

        spec = node_name.split('@')

        # 'latest' names no installed version: with a guess mode the installed one is guessed, as for a bare name
        if len(spec) == 2 and (spec[1] != 'latest' or guess_mode is None):
            node_name = spec[0]
            version_spec = spec[1]

            if version_spec == 'latest':
                if node_name not in self.cnr_map:
                    print(f"ERROR: '{node_name}' is not a CNR node.")
                    return None
                else:
                    version_spec = self.cnr_map[node_name]['latest_version']['version']

            if guess_mode == 'active' and not self.is_enabled(node_name, version_spec):
                return None
            elif guess_mode == 'inactive' and not self.is_disabled(node_name, version_spec):
                return None

        elif guess_mode in ['active', 'inactive']:
            node_name = spec[0]
            version_spec = self.resolve_unspecified_version(node_name, guess_mode=guess_mode)
            if version_spec is None:
                return None
        else:
            node_name = spec[0]
            version_spec = self.resolve_unspecified_version(node_name)
            if version_spec is None:
                return None

        return node_name, version_spec, len(spec) > 1

    def resolve_from_path(self, fullpath):
        url = git_utils.git_url(fullpath)
        if url:
            url = git_utils.normalize_url(url)

            cnr = self.get_cnr_by_repo(url)
            commit_hash = git_utils.get_commit_hash(fullpath)
            if cnr:
                cnr_utils.generate_cnr_id(fullpath, cnr['id'])
                return {'id': cnr['id'], 'cnr': cnr, 'ver': 'nightly', 'hash': commit_hash}
            else:
                return {'id': unknown_node_id(url), 'ver': 'unknown', 'hash': commit_hash}
        else:
            info = cnr_utils.read_cnr_info(fullpath)

            if info:
                cnr = self.cnr_map.get(info['id'])
                if cnr:
                    # normalize version
                    # for example: 2.5 -> 2.5.0
                    ver = str(manager_util.StrictVersion(info['version']))
                    return {'id': cnr['id'], 'cnr': cnr, 'ver': ver}
                else:
                    return None
            else:
                return None

    def update_cache_at_path(self, fullpath):
        node_package = InstalledNodePackage.from_fullpath(fullpath, self.resolve_from_path)
        self.installed_node_packages[node_package.id] = node_package

        installation = invalid_installation(node_package)
        if installation is not None:
            self.invalid_installations[installation.fullpath] = installation
        unknown = self.unknown_active_nodes if node_package.is_enabled else self.unknown_inactive_nodes
        takes_unknown_key = installation is None or node_package.id not in unknown

        if node_package.is_disabled and node_package.is_unknown and takes_unknown_key:
            url = git_utils.git_url(node_package.fullpath)
            if url is not None:
                url = git_utils.normalize_url(url)
            self.unknown_inactive_nodes[node_package.id] = (url, node_package.fullpath)

        if node_package.is_disabled and node_package.is_nightly:
            self.nightly_inactive_nodes[node_package.id] = node_package.fullpath

        if node_package.is_enabled and not node_package.is_unknown:
            self.active_nodes[node_package.id] = node_package.version, node_package.fullpath

        if node_package.is_enabled and node_package.is_unknown and takes_unknown_key:
            url = git_utils.git_url(node_package.fullpath)
            if url is not None:
                url = git_utils.normalize_url(url)
            self.unknown_active_nodes[node_package.id] = (url, node_package.fullpath)

        if node_package.is_from_cnr and node_package.is_disabled:
            self.add_to_cnr_inactive_nodes(node_package.id, node_package.version, node_package.fullpath)

    def invalid_pack_id(self, installation):
        for name in (installation.project_name, installation.unknown_key):
            cnr = self.cnr_map.get(name) if name else None
            if cnr is not None:
                return cnr['id']

        return installation.project_name.lower() if installation.project_name else installation.unknown_key

    def invalid_installations_snapshot(self):
        return list(self.invalid_installations.values())

    def invalid_installations_of(self, node_id):
        return [x for x in self.invalid_installations_snapshot() if self.invalid_pack_id(x).lower() == node_id.lower()]

    def registry_folders_of(self, node_id):
        folders = [self.active_nodes[node_id][1]] if node_id in self.active_nodes else []
        if node_id in self.nightly_inactive_nodes:
            folders.append(self.nightly_inactive_nodes[node_id])

        return folders + list(self.cnr_inactive_nodes.get(node_id, {}).values())

    def unknown_folders_of(self, node_id):
        return [nodes[node_id][1] for nodes in (self.unknown_active_nodes, self.unknown_inactive_nodes) if node_id in nodes]

    def installed_folders_of(self, node_id):
        return self.registry_folders_of(node_id) + self.unknown_folders_of(node_id)

    def has_no_valid_installation(self, node_id):
        return all(x in self.invalid_installations for x in self.installed_folders_of(node_id))

    def forget_folders(self, folders):
        folders = set(folders)
        for nodes in (self.active_nodes, self.unknown_active_nodes, self.unknown_inactive_nodes):
            for key in [key for key, value in nodes.items() if value[1] in folders]:
                del nodes[key]
        for key in [key for key, path in self.nightly_inactive_nodes.items() if path in folders]:
            del self.nightly_inactive_nodes[key]
        for key, versions in list(self.cnr_inactive_nodes.items()):
            for ver in [ver for ver, path in versions.items() if path in folders]:
                del versions[ver]
            if not versions:
                del self.cnr_inactive_nodes[key]
        for folder in folders:
            self.invalid_installations.pop(folder, None)

    def forget_gone_disabled_versions_if_one_is_left(self, node_id):
        disabled = self.cnr_inactive_nodes.get(node_id, {})
        gone = [x for x in disabled.values() if not os.path.exists(x)]
        if len(gone) < len(disabled):
            self.forget_folders(gone)

    def move_invalid_installation(self, from_path, to_path, enabled):
        x = self.invalid_installations.pop(from_path, None)
        if x is not None:
            self.invalid_installations[to_path] = InvalidInstallation(to_path, x.unknown_key, x.project_name, enabled)

    def is_updatable(self, node_id):
        cur_ver = self.get_cnr_active_version(node_id)
        latest_ver = self.cnr_map[node_id]['latest_version']['version']

        if cur_ver and latest_ver:
            return self.safe_version(latest_ver) > self.safe_version(cur_ver)

        return False

    def is_enabled(self, node_id, version_spec=None):
        """
        1. true if node_id@<specified_version> is enabled
        2. true if node_id@<any> is enabled and version_spec==None
        3. false otherwise
        """
        if version_spec == "cnr":
            return self.get_cnr_active_version(node_id) not in [None, 'nightly']
        elif version_spec == 'unknown' and self.is_unknown_active(node_id):
            return True
        elif version_spec is not None and self.get_cnr_active_version(node_id) == version_spec:
            return True
        elif version_spec is None and (node_id in self.active_nodes or node_id in self.unknown_active_nodes):
            return True
        return False

    def is_disabled(self, node_id, version_spec=None):
        """
        1. node_id@unknown is disabled if version_spec is @unknown
        2. node_id@nightly is disabled if version_spec is @nightly
        4. node_id@<specified_version> is disabled if version_spec is not None
        5. not exists (active node_id) if version_spec is None
        """
        if version_spec == "unknown":
            return node_id in self.unknown_inactive_nodes
        elif version_spec == "nightly":
            return node_id in self.nightly_inactive_nodes
        elif version_spec == "cnr":
            res = self.cnr_inactive_nodes.get(node_id, None)
            if res is None:
                return False

            res = [x for x in res.keys() if x != 'nightly']
            return len(res) > 0
        elif version_spec is not None:
            return version_spec in self.cnr_inactive_nodes.get(node_id, [])

        if node_id in self.nightly_inactive_nodes:
            return True
        elif node_id in self.unknown_inactive_nodes:
            return True

        # cnr_inactive_nodes holds a version -> path dict; comparing the dict
        # to version_spec (None here) is always False, so a disabled CNR pack
        # looked active and enable never restored it. Any non-nightly inactive
        # version counts, mirroring the explicit "cnr" branch above.
        target = self.cnr_inactive_nodes.get(node_id, None)
        if target and any(ver != 'nightly' for ver in target.keys()):
            return True

        return False

    def is_registered_in_cnr(self, node_id):
        return node_id in self.cnr_map

    def get_cnr_active_version(self, node_id):
        res = self.active_nodes.get(node_id)
        if res:
            return res[0]
        else:
            return None

    def is_unknown_active(self, node_id):
        return node_id in self.unknown_active_nodes

    def add_to_cnr_inactive_nodes(self, node_id, ver, fullpath):
        ver_map = self.cnr_inactive_nodes.get(node_id)
        if ver_map is None:
            ver_map = {}
            self.cnr_inactive_nodes[node_id] = ver_map

        ver_map[ver] = fullpath

    def get_from_cnr_active_nodes(self, node_id):
        ver_path = self.active_nodes.get(node_id)
        if ver_path is None:
            return None

        return ver_path[0]

    def get_from_cnr_inactive_nodes(self, node_id, ver=None):
        ver_map = self.cnr_inactive_nodes.get(node_id)
        if ver_map is None:
            return None

        if ver is not None:
            return ver_map.get(ver)

        latest = None
        for k, v in ver_map.items():
            if latest is None or self.safe_version(k) > self.safe_version(latest[0]):
                latest = k, v

        return latest

    async def reload(self, cache_mode, dont_wait=True, update_cnr_map=True):
        self.custom_node_map_cache = {}
        self.cnr_inactive_nodes = {}      # node_id -> node_version -> fullpath
        self.nightly_inactive_nodes = {}  # node_id -> fullpath
        self.unknown_inactive_nodes = {}  # node_id -> repo url * fullpath
        self.unknown_active_nodes = {}    # node_id -> repo url * fullpath
        self.active_nodes = {}            # node_id -> node_version * fullpath
        self.invalid_installations = {}

        if get_config()['network_mode'] != 'public':
            dont_wait = True

        if update_cnr_map:
            # reload 'cnr_map' and 'repo_cnr_map'
            cnrs = await cnr_utils.get_cnr_data(cache_mode=cache_mode=='cache', dont_wait=dont_wait)

            for x in cnrs:
                self.cnr_map[x['id']] = x

            with_repository = [x for x in cnrs if 'repository' in x]
            # an entry written with a slash at the end goes in first, so that it takes the key of a repository from no other entry
            written_with_slash_first = sorted(with_repository, key=lambda x: not x['repository'].endswith('/'))
            for x in written_with_slash_first:
                self.repo_cnr_map[git_utils.normalize_url(x['repository'])] = x

        # reload node status info from custom_nodes/*
        for custom_nodes_path in folder_paths.get_folder_paths('custom_nodes'):
            for x in os.listdir(custom_nodes_path):
                fullpath = os.path.join(custom_nodes_path, x)
                if os.path.isdir(fullpath):
                    if x not in ['__pycache__', '.disabled']:
                        self.update_cache_at_path(fullpath)

        # reload node status info from custom_nodes/.disabled/*
        for custom_nodes_path in folder_paths.get_folder_paths('custom_nodes'):
            disabled_dir = os.path.join(custom_nodes_path, '.disabled')
            if os.path.exists(disabled_dir):
                for x in os.listdir(disabled_dir):
                    fullpath = os.path.join(disabled_dir, x)
                    if os.path.isdir(fullpath) and x not in (REINSTALL_HOLDING_PLACE, REINSTALL_ARCHIVE):
                        self.update_cache_at_path(fullpath)

    @staticmethod
    async def load_nightly(channel, mode):
        if channel is None:
            return {}

        res = {}

        channel_url = normalize_channel(channel)
        if channel_url:
            if mode not in ['remote', 'local', 'cache']:
                rich.print(f"[bold red]ERROR: Invalid mode is specified `--mode {escape(mode)}`[/bold red]", file=sys.stderr)
                return {}

        # validate channel - only the channel set by the user is allowed.
        if channel_url not in valid_channels:
            logging.error(f'[ComfyUI-Manager] An invalid channel was used: {channel_url}')
            raise InvalidChannel(channel_url)

        json_obj = await get_data_by_mode(mode, 'custom-node-list.json', channel_url=channel_url)
        for x in json_obj['custom_nodes']:
            try:
                for y in x['files']:
                    if 'github.com' in y and not (y.endswith('.py') or y.endswith('.js')):
                        res[unknown_node_id(y)] = (x, False)

                if 'id' in x:
                    if x['id'] not in res:
                        res[x['id']] = (x, True)
            except:
                logging.error(f"[ComfyUI-Manager] broken item:{x}")

        return res

    async def get_custom_nodes(self, channel, mode):
        if channel is None and mode is None:
            channel = 'default'
            mode = 'cache'

        channel = normalize_channel(channel)
        cache = self.custom_node_map_cache.get((channel, mode)) # CNR/nightly should always be based on the default channel.

        if cache is not None:
            return cache

        channel = normalize_channel(channel)
        nodes = await self.load_nightly(channel, mode)

        res = NormalizedKeyDict()
        added_cnr = set()
        for v in nodes.values():
            v = v[0]
            if len(v['files']) == 1:
                cnr = self.get_cnr_by_repo(v['files'][0])
                if cnr:
                    if 'latest_version' not in cnr:
                        v['cnr_latest'] = '0.0.0'
                    else:
                        v['cnr_latest'] = cnr['latest_version']['version']
                    v['id'] = cnr['id']
                    v['author'] = cnr['publisher']['name']
                    v['title'] = cnr['name']
                    v['description'] = cnr['description']
                    v['health'] = '-'
                    if 'repository' in cnr:
                        v['repository'] = cnr['repository']
                    added_cnr.add(cnr['id'])
                    node_id = v['id']
                else:
                    node_id = unknown_node_id(v['files'][0])
                    v['repository'] = v['files'][0]
                res[node_id] = v
            elif len(v['files']) > 1:
                res[v['files'][0]] = v  # A custom node composed of multiple url is treated as a single repository with one representative path

        self.custom_node_map_cache[(channel, mode)] = res
        return res

    @staticmethod
    def safe_version(ver_str):
        try:
            return version.parse(ver_str)
        except:
            return version.parse("0.0.0")

    def execute_install_script(self, url, repo_path, no_deps=False, fixed=None):
        install_script_path = os.path.join(repo_path, "install.py")
        requirements_path = os.path.join(repo_path, "requirements.txt")

        res = True
        if os.path.exists(requirements_path) and not no_deps:
            print("Install: pip packages")
            pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, manager_files_path if manager_migration.has_system_user_api() else None)
            lines = manager_util.robust_readlines(requirements_path)
            # a fix is held back by what the same fix has done, and not by an install or another fix of the session
            done = self.processed_install if fixed is None else fixed
            for line in lines:
                install_args = manager_util.pip_install_args(line, cm_global.pip_overrides)
                package_name = ' '.join(install_args)
                names_a_path = any(os.path.exists(os.path.join(repo_path, re.split(r'[\[;]', arg)[0].strip())) for arg in install_args)
                if names_a_path:
                    package_name = f'{repo_path}: {package_name}'
                if install_args and package_name not in done:
                    install_cmd = manager_util.make_pip_cmd(["install", *install_args]) if fixed is None else manager_util.fix_cmd(install_args)
                    res = res and try_install_script(url, repo_path, install_cmd)
                    if res:
                        self.processed_install.add(package_name)
                        done.add(package_name)

            pip_fixer.fix_broken()

        if os.path.exists(install_script_path) and install_script_path not in self.processed_install:
            print("Install: install script")
            install_cmd = [sys.executable, "install.py"]
            res = res and try_install_script(url, repo_path, install_cmd)
            if res:
                self.processed_install.add(install_script_path)

        return res

    def check_fix(self, node_id, version_spec):
        info = self.unknown_active_nodes.get(node_id) if version_spec == 'unknown' else self.active_nodes.get(node_id)
        if info is None or not os.path.exists(info[1]):
            return ManagedResult('fix').fail(f'not found: {node_id}@{version_spec}')

        return Plan('fix', {'id': node_id, 'version': version_spec}, info[1])

    def unified_fix(self, node_id, version_spec, no_deps=False, fixed=None):
        """
        fix dependencies

        `fixed`: the requirement lines that this fix has done, for a fix of several packs to share
        """
        plan = self.check_fix(node_id, version_spec)
        if not isinstance(plan, Plan):
            return plan

        cancel_lazy_delete(plan.found)
        if not self.execute_install_script(node_id, plan.found, no_deps=no_deps, fixed=set() if fixed is None else fixed):
            return ManagedResult('fix').fail(f"Failed to execute install script: {node_id}@{version_spec}")

        return ManagedResult('fix')

    def _get_cnr_install_info(self, node_id, version_spec):
        node_info = cnr_utils.install_node(node_id, version_spec)
        if node_info is not None and node_info.status == 'NodeVersionStatusFlagged' and not manager_funcs.is_flagged_install_allowed():
            logging.error(manager_util.FLAGGED_NODEPACK_INSTALL_GUIDANCE)
            raise PermissionError(manager_util.FLAGGED_NODEPACK_INSTALL_ERROR)
        return node_info

    def cnr_switch_version(self, node_id, version_spec=None, no_deps=False, return_postinstall=False):
        result = ManagedResult('switch-cnr')

        try:
            node_info = self._get_cnr_install_info(node_id, version_spec)
        except PermissionError as exc:
            return result.fail(str(exc))
        if node_info is None or not node_info.download_url:
            return result.fail(f'not available node: {node_id}@{version_spec}')

        return self._cnr_switch_version(node_id, node_info, no_deps, return_postinstall)

    def _cnr_switch_version(self, node_id, node_info, no_deps=False, return_postinstall=False):
        """Apply a switch using the validated install response."""
        if self.active_nodes[node_id][0] == node_info.version:
            cancel_lazy_delete(self.active_nodes[node_id][1])
            return ManagedResult('skip').with_msg("Up to date")

        result = ManagedResult('switch-cnr')
        version_spec = node_info.version

        install_path = self.active_nodes[node_id][1]
        cancel_lazy_delete(install_path)

        # 1. download
        archive_name = f"CNR_temp_{str(uuid.uuid4())}.zip"  # should be unpredictable name - security precaution
        download_path = os.path.join(get_default_custom_nodes_path(), archive_name)
        manager_downloader.basic_download_url(node_info.download_url, get_default_custom_nodes_path(), archive_name)

        try:
            extracted = manager_util.switch_package_files(download_path, install_path)
        finally:
            os.remove(download_path)

        if extracted is None:
            if len(os.listdir(install_path)) == 0:
                shutil.rmtree(install_path)

            return result.fail(f'Empty archive file: {node_id}@{version_spec}')

        tracking_info_file = os.path.join(install_path, '.tracking')
        with open(tracking_info_file, "w", encoding='utf-8') as file:
            file.write('\n'.join(list(extracted)))

        result.target = version_spec

        def postinstall():
            res = self.execute_install_script(f"{node_id}@{version_spec}", install_path, no_deps=no_deps)
            return res

        if return_postinstall:
            return result.with_postinstall(postinstall)
        else:
            if not postinstall():
                return result.fail(f"Failed to execute install script: {node_id}@{version_spec}")

        return result

    def enabled_folders(self, node_id, version_spec):
        return [nodes[node_id][1] for nodes in ([self.unknown_active_nodes] if version_spec == 'unknown' else [self.active_nodes] if version_spec is not None
                                                else [self.active_nodes, self.unknown_active_nodes]) if node_id in nodes]

    def replacement_refusal(self, node_id, to_path):
        enabled = self.active_nodes.get(node_id)
        on_disk = enabled is not None and os.path.exists(enabled[1])
        if os.path.lexists(to_path) and not (on_disk and os.path.samestat(os.lstat(enabled[1]), os.lstat(to_path))):
            return ManagedResult('disable').fail(f'Destination already exists: {to_path}')

        if on_disk:
            outcome = self.check_disable(node_id, False)
            if not isinstance(outcome, Plan):
                return outcome

        return None

    def disable_for_replacement(self, node_id, to_path):
        """
        Disable the enabled version of node_id, for another version that goes to to_path.
        Fails with nothing changed when anything but the folder of the enabled version is at to_path,
        and raises with nothing changed when the deletion put off at to_path cannot be taken back.
        """
        refusal = self.replacement_refusal(node_id, to_path)
        if refusal is not None:
            return refusal

        cancel_lazy_delete(to_path)
        enabled = self.active_nodes.get(node_id)
        if enabled is not None and os.path.exists(enabled[1]):
            return self.unified_disable(node_id, False)

        return ManagedResult('disable')

    def check_enable(self, node_id, version_spec=None):
        result = ManagedResult('enable')

        if version_spec is None:
            version_spec = self.resolve_unspecified_version(node_id, guess_mode='inactive')

        if self.is_enabled(node_id, version_spec):
            return ManagedResult('skip').with_msg('Already enabled').keeping(self.enabled_folders(node_id, version_spec))

        if 'comfyui-manager' in node_id.lower():
            return result.fail(f"ignored: enabling '{node_id}'")

        if version_spec is None:
            return result.fail(f'Specified inactive node not exists: {node_id}')

        if not self.is_disabled(node_id, version_spec):
            return ManagedResult('skip').with_msg('Not installed')

        if version_spec == 'unknown':
            from_path = self.unknown_inactive_nodes[node_id][1]
        elif version_spec == 'nightly':
            from_path = self.nightly_inactive_nodes[node_id]
        else:
            cnr_info = self.cnr_inactive_nodes[node_id]
            if version_spec == "cnr":
                version_spec = next(iter(cnr_info))
            from_path = cnr_info[version_spec]

        if not os.path.exists(from_path):
            return result.fail(f'Specified inactive node path not exists: {from_path}')

        to_path = os.path.join(extract_base_custom_nodes_dir(from_path), node_id)
        if version_spec == 'unknown':
            if os.path.lexists(to_path):
                return result.fail(f'Destination already exists: {to_path}')
        else:
            refusal = self.replacement_refusal(node_id, to_path)
            if refusal is not None:
                return refusal

        return Plan('enable', {'id': node_id, 'version': version_spec}, (from_path, to_path))

    def unified_enable(self, node_id: str, version_spec=None):
        """
        priority if version_spec == None
        1. CNR latest in disk
        2. nightly
        3. unknown
        """
        plan = self.check_enable(node_id, version_spec)
        if not isinstance(plan, Plan):
            take_back_put_off_deletion(plan)
            return plan

        version_spec = plan.params['version']
        from_path, to_path = plan.found
        if version_spec == 'unknown':
            cancel_lazy_delete(to_path)
        else:
            res = self.disable_for_replacement(node_id, to_path)
            if not res.result:
                return res

        # move from disk
        os.rename(from_path, to_path)

        # update cache
        result = ManagedResult('enable')
        if version_spec == 'unknown':
            self.unknown_active_nodes[node_id] = self.unknown_inactive_nodes[node_id][0], to_path
            del self.unknown_inactive_nodes[node_id]
            self.move_invalid_installation(from_path, to_path, True)
            return result.with_target(to_path)
        elif version_spec == 'nightly':
            del self.nightly_inactive_nodes[node_id]
        else:
            del self.cnr_inactive_nodes[node_id][version_spec]

        self.active_nodes[node_id] = version_spec, to_path
        return result.with_target(to_path)

    def check_disable(self, node_id, is_unknown):
        if 'comfyui-manager' in node_id.lower():
            return ManagedResult('disable').fail(f"ignored: disabling '{node_id}'")

        version_spec = 'unknown' if is_unknown else None
        if not self.is_enabled(node_id, version_spec):
            if not self.is_disabled(node_id, version_spec):
                return ManagedResult('skip').with_msg('Not installed')
            else:
                return ManagedResult('skip').with_msg('Already disabled').keeping(
                    self.unknown_folders_of(node_id) if is_unknown else self.registry_folders_of(node_id))

        active = self.unknown_active_nodes.get(node_id) if is_unknown else self.active_nodes.get(node_id)
        if active is None or not os.path.exists(active[1]):
            return ManagedResult('disable').fail(f'Specified active node not exists: {node_id}')

        # NOTE: A disabled node may have multiple versions, so preserve it using the `@ suffix`.
        name = node_id if is_unknown else f"{node_id}@{active[0].replace('.', '_')}"
        to_path = os.path.join(extract_base_custom_nodes_dir(active[1]), '.disabled', name)
        if os.path.lexists(to_path):
            return ManagedResult('disable').fail(f'Destination already exists: {to_path}')

        return Plan('disable', {'id': node_id, 'is_unknown': is_unknown}, to_path)

    def unified_disable(self, node_id: str, is_unknown, version_spec=None):
        named_version_is_disabled_beside_an_enabled_one = version_spec is not None and not self.is_enabled(node_id, version_spec) \
            and self.is_disabled(node_id, version_spec) and self.is_enabled(node_id, 'unknown' if is_unknown else None)
        if named_version_is_disabled_beside_an_enabled_one:
            cancel_lazy_delete(self.unknown_inactive_nodes[node_id][1] if version_spec == 'unknown'
                               else self.nightly_inactive_nodes[node_id] if version_spec == 'nightly'
                               else self.cnr_inactive_nodes[node_id][version_spec])
            return ManagedResult('skip').with_msg('Already disabled')

        plan = self.check_disable(node_id, is_unknown)
        if not isinstance(plan, Plan):
            take_back_put_off_deletion(plan)
            return plan

        to_path = plan.found
        nodes = self.unknown_active_nodes if is_unknown else self.active_nodes
        ver_or_url, from_path = nodes[node_id]
        cancel_lazy_delete(to_path)
        os.makedirs(os.path.dirname(to_path), exist_ok=True)
        os.rename(from_path, to_path)
        result = ManagedResult('disable')
        result.append((from_path, to_path))
        del nodes[node_id]

        if is_unknown:
            self.unknown_inactive_nodes[node_id] = ver_or_url, to_path
            self.move_invalid_installation(from_path, to_path, False)
        elif ver_or_url == 'nightly':
            self.nightly_inactive_nodes[node_id] = to_path
        else:
            self.add_to_cnr_inactive_nodes(node_id, ver_or_url, to_path)

        return result

    def check_uninstall(self, node_id, is_unknown):
        if 'comfyui-manager' in node_id.lower():
            return ManagedResult('uninstall').fail(f"ignored: uninstalling '{node_id}'")

        plan = Plan('uninstall', {'id': node_id, 'is_unknown': is_unknown})
        if is_unknown:
            return plan if any(os.path.exists(x) for x in self.unknown_folders_of(node_id)) else ManagedResult('skip')

        if any(os.path.exists(x) for x in self.registry_folders_of(node_id)):
            return plan
        if self.has_no_valid_installation(node_id) and any(os.path.exists(x.fullpath) for x in self.invalid_installations_of(node_id)):
            return plan
        return ManagedResult('skip').with_msg('Not installed')

    def unified_uninstall(self, node_id: str, is_unknown: bool):
        """
        Remove whole installed custom nodes including inactive nodes
        """
        plan = self.check_uninstall(node_id, is_unknown)
        if not isinstance(plan, Plan):
            return plan

        result = ManagedResult('uninstall')
        if is_unknown:
            for nodes in (self.unknown_active_nodes, self.unknown_inactive_nodes):
                repo_and_path = nodes.get(node_id)
                if repo_and_path is not None and os.path.exists(repo_and_path[1]):
                    if try_rmtree(node_id, repo_and_path[1]):
                        result.append(repo_and_path[1])
                        del nodes[node_id]
                        self.invalid_installations.pop(repo_and_path[1], None)
                    else:
                        result.deletions_put_off.append(repo_and_path[1])
            if result.deletions_put_off:
                return result.fail(f"Removal has not completed. Scheduled for deletion upon restart: {', '.join(result.deletions_put_off)}")
            return result

        # remove from actives
        ver_and_path = self.active_nodes.get(node_id)

        if ver_and_path is not None and os.path.exists(ver_and_path[1]):
            if try_rmtree(node_id, ver_and_path[1]):
                result.items.append(ver_and_path)
                del self.active_nodes[node_id]
            else:
                result.deletions_put_off.append(ver_and_path[1])

        # remove from nightly inactives
        fullpath = self.nightly_inactive_nodes.get(node_id)
        if fullpath is not None and os.path.exists(fullpath):
            if try_rmtree(node_id, fullpath):
                result.items.append(('nightly', fullpath))
                del self.nightly_inactive_nodes[node_id]
            else:
                result.deletions_put_off.append(fullpath)

        # remove from cnr inactives
        ver_map = self.cnr_inactive_nodes.get(node_id)
        if ver_map is not None:
            for key, fullpath in list(ver_map.items()):
                if try_rmtree(node_id, fullpath):
                    result.items.append((key, fullpath))
                    del ver_map[key]
                else:
                    result.deletions_put_off.append(fullpath)
            if not ver_map:
                del self.cnr_inactive_nodes[node_id]

        if not result.deletions_put_off and len(result.items) == 0 and self.has_no_valid_installation(node_id):
            for installation in self.invalid_installations_of(node_id):
                if not os.path.exists(installation.fullpath):
                    self.forget_folders([installation.fullpath])
                elif try_rmtree(node_id, installation.fullpath):
                    result.append(('unknown', installation.fullpath))
                    self.forget_folders([installation.fullpath])
                else:
                    result.deletions_put_off.append(installation.fullpath)

        if result.deletions_put_off:
            return result.fail(f"Removal has not completed. Scheduled for deletion upon restart: {', '.join(result.deletions_put_off)}")

        return result

    def cnr_install(self, node_id: str, version_spec=None, no_deps=False, return_postinstall=False):
        result = ManagedResult('install-cnr')

        if 'comfyui-manager' in node_id.lower():
            return result.fail(f"ignored: installing '{node_id}'")

        try:
            node_info = self._get_cnr_install_info(node_id, version_spec)
        except PermissionError as exc:
            return result.fail(str(exc))
        if node_info is None or not node_info.download_url:
            return result.fail(f'not available node: {node_id}@{version_spec}')

        result = self._cnr_install(node_id, node_info, no_deps, return_postinstall)
        # Keep the requested version in the public result.
        if result.target is not None:
            result.target = version_spec
        return result

    def _cnr_install(self, node_id, node_info, no_deps=False, return_postinstall=False, clean_up=None):
        """Install using the checked CNR response."""
        clean_up = clean_up or try_rmtree
        result = ManagedResult('install-cnr')
        version_spec = node_info.version

        archive_name = f"CNR_temp_{str(uuid.uuid4())}.zip"  # should be unpredictable name - security precaution
        download_path = os.path.join(get_default_custom_nodes_path(), archive_name)

        # re-download. I cannot trust existing file.
        if os.path.exists(download_path):
            os.remove(download_path)

        # install_path
        install_path = os.path.join(get_default_custom_nodes_path(), node_id)
        if os.path.exists(install_path):
            return result.fail(f'Install path already exists: {install_path}')

        cancel_lazy_delete(install_path)
        try:
            manager_downloader.download_url(node_info.download_url, get_default_custom_nodes_path(), archive_name)
        except Exception:
            manager_downloader.remove_failed_download(get_default_custom_nodes_path(), archive_name)
            raise
        os.makedirs(install_path, exist_ok=True)
        try:
            extracted = manager_util.extract_package_as_zip(download_path, install_path)
        except Exception as e:
            # A failed extraction used to leave the fresh directory (and the
            # archive) behind, and the next install of this node refused with
            # 'Install path already exists' until the user cleaned up by hand.
            # try_rmtree: an entry it cannot delete gets scheduled for deletion
            # at the next start instead of silently staying and re-blocking the
            # retry.
            # A cleanup that fails as well is logged: the extraction error is
            # the one to report.
            try:
                clean_up(node_id, install_path)
            except Exception as cleanup_error:
                logging.warning(f"[ComfyUI-Manager] Failed to clean up '{install_path}': {cleanup_error}")
            if os.path.exists(download_path):
                try:
                    os.remove(download_path)
                except OSError:
                    pass
            return result.fail(f'Failed to extract archive: {node_id}@{version_spec}: {e}')
        if os.path.exists(download_path):
            try:
                os.remove(download_path)
            except OSError:
                pass
        result.to_path = install_path

        if extracted is None:
            # not a ZIP: the archive is already removed above; remove the
            # fresh directory with the same cleanup as the error path
            try:
                clean_up(node_id, install_path)
            except Exception as cleanup_error:
                logging.warning(f"[ComfyUI-Manager] Failed to clean up '{install_path}': {cleanup_error}")
            return result.fail(f'Empty archive file: {node_id}@{version_spec}')

        # create .tracking file
        tracking_info_file = os.path.join(install_path, '.tracking')
        with open(tracking_info_file, "w", encoding='utf-8') as file:
            file.write('\n'.join(extracted))

        result.target = version_spec

        def postinstall():
            return self.execute_install_script(node_id, install_path, no_deps=no_deps)

        if return_postinstall:
            return result.with_postinstall(postinstall)
        else:
            if not postinstall():
                return result.fail(f"Failed to execute install script: {node_id}@{version_spec}")

        return result

    def repo_install(self, url: str, repo_path: str, no_deps=False, return_postinstall=False):
        result = ManagedResult('install-git')
        result.append(url)

        if 'comfyui-manager' in url.lower():
            return result.fail(f"ignored: installing '{git_utils.url_without_credentials(url)}'")

        if not is_valid_url(url):
            return result.fail(f"Invalid git url: {git_utils.url_without_credentials(url)}")

        if url.endswith("/"):
            url = url[:-1]
        clone_progress = None
        try:
            # Clone the repository from the remote URL
            clone_url = git_utils.get_url_for_clone(url)
            print(f"Download: git clone '{git_utils.url_without_credentials(clone_url)}'")
            cancel_lazy_delete(repo_path)
            clone_progress = GitProgress()
            repo = git.Repo.clone_from(clone_url, repo_path, recursive=True, progress=clone_progress)
            repo.git.clear_cache()
            repo.close()

            # an install script that ran in this folder was of the pack that was there before the clone
            self.processed_install.discard(os.path.join(repo_path, 'install.py'))

            def postinstall():
                return self.execute_install_script(git_utils.url_without_credentials(url), repo_path, no_deps=no_deps)

            if return_postinstall:
                return result.with_postinstall(postinstall)
            else:
                if not postinstall():
                    return result.fail(f"Failed to execute install script: {git_utils.url_without_credentials(url)}")

        except Exception as e:
            traceback.print_exc()
            reason = failure_reason(e, clone_progress)
            return result.fail(f"Install(git-clone) error[2]: {git_utils.url_without_credentials(url)} / {reason}", reason)

        print("Installation was successful.")
        return result

    def repo_update(self, repo_path, no_deps=False, return_postinstall=False):
        result = ManagedResult('update-git')

        if not os.path.exists(os.path.join(repo_path, '.git')):
            return result.fail(f'Not a git repository: {repo_path}')

        # version check
        with git.Repo(repo_path) as repo:
            if repo.head.is_detached:
                if not switch_to_default_branch(repo, get_remote_name(repo)):
                    return result.fail(f"Failed to switch to default branch: {repo_path}")

            current_branch = repo.active_branch
            branch_name = current_branch.name

            if current_branch.tracking_branch() is None:
                print(f"[ComfyUI-Manager] There is no tracking branch ({current_branch})")
                remote_name = get_remote_name(repo)
            else:
                remote_name = current_branch.tracking_branch().remote_name

            if remote_name is None:
                return result.fail(f"Failed to get remote when installing: {repo_path}")

            remote = repo.remote(name=remote_name)

            try:
                remote.fetch()
            except Exception as e:
                if 'detected dubious' in str(e):
                    print(f"[ComfyUI-Manager] Try fixing 'dubious repository' error on '{repo_path}' repository")
                    safedir_path = repo_path.replace('\\', '/')
                    subprocess.run(['git', 'config', '--global', '--add', 'safe.directory', safedir_path])
                    try:
                        remote.fetch()
                    except Exception as e:
                        print("\n[ComfyUI-Manager] Failed to fixing repository setup. Please execute this command on cmd: \n"
                              "-----------------------------------------------------------------------------------------\n"
                              f'git config --global --add safe.directory "{safedir_path}"\n'
                              "-----------------------------------------------------------------------------------------\n")
                        return result.fail(f"Failed to fetch: {repo_path} / {failure_reason(e)}")
                else:
                    return result.fail(f"Failed to fetch: {repo_path} / {failure_reason(e)}")

            commit_hash = repo.head.commit.hexsha
            if f'{remote_name}/{branch_name}' in repo.refs:
                remote_commit_hash = repo.refs[f'{remote_name}/{branch_name}'].object.hexsha
            else:
                return result.fail(f"Not updatable branch: {branch_name}")

            if commit_hash != remote_commit_hash:
                git_pull(repo_path)

                if len(repo.remotes) > 0:
                    url = repo.remotes[0].url
                else:
                    url = "unknown repo"

                def postinstall():
                    return self.execute_install_script(url, repo_path, no_deps=no_deps)

                if return_postinstall:
                    return result.with_postinstall(postinstall)
                else:
                    if not postinstall():
                        return result.fail(f"Failed to execute install script: {url}")

                return result
            else:
                return ManagedResult('skip').with_msg('Up to date')

    def check_update(self, node_id, version_spec=None):
        if version_spec is None:
            version_spec = self.resolve_unspecified_version(node_id, guess_mode='active')

        active = self.unknown_active_nodes.get(node_id) if version_spec == 'unknown' else self.active_nodes.get(node_id)
        if active is None:
            invalid = [x.fullpath for x in self.invalid_installations_of(node_id)]
        else:
            invalid = [active[1]] if active[1] in self.invalid_installations else []
        if invalid:
            paths = ', '.join(invalid)
            return ManagedResult('update').fail(f"Cannot update '{node_id}': this nodepack was not installed through ComfyUI-Manager, or its installation is damaged, so the Manager cannot update it. Reinstalling deletes its folder ({paths}) and installs the nodepack again.").with_target(version_spec).with_ver('unknown')

        if version_spec is None or not self.is_enabled(node_id, version_spec if version_spec in ('nightly', 'unknown') else 'cnr') or not os.path.exists(active[1]):
            return ManagedResult('update').fail(f'Update not available: {node_id}@{version_spec}').with_ver(version_spec)

        params = {'id': node_id, 'version': version_spec}
        if version_spec in ('nightly', 'unknown'):
            return Plan('update', params, active[1])

        try:
            node_info = self._get_cnr_install_info(node_id, None)
        except PermissionError as exc:
            return ManagedResult('switch-cnr').fail(str(exc)).with_ver('cnr')
        if node_info is None or not node_info.download_url:
            return ManagedResult('switch-cnr').fail(f'not available node: {node_id}@None').with_ver('cnr')
        if active[0] == node_info.version:
            return ManagedResult('skip').with_msg("Up to date").with_ver('cnr').keeping([active[1]])

        return Plan('update', params, node_info)

    def unified_update(self, node_id, version_spec=None, no_deps=False, return_postinstall=False):
        orig_print(f"Updating: {node_id}")

        plan = self.check_update(node_id, version_spec)
        if not isinstance(plan, Plan):
            take_back_put_off_deletion(plan)
            return plan

        version_spec = plan.params['version']
        if version_spec in ('nightly', 'unknown'):
            cancel_lazy_delete(plan.found)
            return self.repo_update(plan.found, no_deps=no_deps, return_postinstall=return_postinstall).with_target(version_spec).with_ver(version_spec)

        return self._cnr_switch_version(node_id, plan.found, no_deps, return_postinstall).with_ver('cnr')

    async def check_install(self, node_id, version_spec, channel=None, mode=None, repo_url=None, skip_post_install=False):
        if 'comfyui-manager' in node_id.lower():
            return ManagedResult('skip').fail(f"ignored: installing '{node_id}'")

        if version_spec is None:
            if self.is_enabled(node_id):
                return ManagedResult('skip').keeping(self.enabled_folders(node_id, None))
            if self.is_disabled(node_id):
                return self.check_enable(node_id)
            version_spec = self.resolve_unspecified_version(node_id)

        if repo_url is None and version_spec in ('unknown', 'nightly'):
            try:
                repo_url = await self.get_git_install_url(node_id, version_spec, channel, mode)
            except InvalidChannel as exc:
                return ManagedResult('fail').fail(exc.reason)
            except LookupError as exc:
                return ManagedResult('install').fail(str(exc))

        if self.is_enabled(node_id, version_spec):
            return ManagedResult('skip').with_target(f"{node_id}@{version_spec}").keeping(self.enabled_folders(node_id, version_spec))
        if self.is_disabled(node_id, version_spec):
            return self.check_enable(node_id, version_spec)

        params = {'id': node_id, 'version': version_spec, 'channel': channel, 'mode': mode, 'repo_url': repo_url, 'skip_post_install': skip_post_install}
        if version_spec in ('unknown', 'nightly'):
            to_path = self._git_install_path(node_id)
            if version_spec == 'nightly' and self.is_enabled(node_id, 'cnr'):
                refusal = self.replacement_refusal(node_id, to_path)
                if refusal is not None:
                    return refusal
            elif os.path.lexists(to_path):
                return ManagedResult('install-git').fail(f'Install path already exists: {to_path}')
            return Plan('install', params)

        try:
            node_info = self._get_cnr_install_info(node_id, version_spec)
        except PermissionError as exc:
            return ManagedResult('install-cnr').fail(str(exc))
        if node_info is None or not node_info.download_url:
            return ManagedResult('install-cnr').fail(f'not available node: {node_id}@{version_spec}')
        version_spec = node_info.version

        if self.is_enabled(node_id, version_spec):
            return ManagedResult('skip').with_msg("Up to date").keeping(self.enabled_folders(node_id, version_spec))
        if self.is_disabled(node_id, version_spec):
            return self.check_enable(node_id, version_spec)

        if self.is_disabled(node_id, 'cnr'):
            outcome = self.check_enable(node_id, 'cnr')
            if not outcome.result:
                return outcome
        elif self.is_enabled(node_id, 'cnr'):
            if not os.path.exists(self.active_nodes[node_id][1]):
                return ManagedResult('install').fail(f'Specified active node not exists: {node_id}')
        else:
            install_path = os.path.join(get_default_custom_nodes_path(), node_id)
            if self.is_enabled(node_id, 'nightly'):
                refusal = self.replacement_refusal(node_id, install_path)
                if refusal is not None:
                    return refusal
            elif os.path.exists(install_path):
                return ManagedResult('install-cnr').fail(f'Install path already exists: {install_path}')

        return Plan('install', {**params, 'version': version_spec}, node_info)

    async def install_by_id(self, node_id: str, version_spec=None, channel=None, mode=None, no_deps=False, return_postinstall=False, repo_url=None):
        """
        priority if version_spec == None
        1. CNR latest
        2. unknown
        """
        if version_spec is None and node_id in self.cnr_map:
            self.forget_gone_disabled_versions_if_one_is_left(node_id)

        plan = await self.check_install(node_id, version_spec, channel, mode, repo_url)
        if not isinstance(plan, Plan):
            take_back_put_off_deletion(plan)
            return plan
        if plan.kind == 'enable':
            return self.unified_enable(node_id, plan.params['version'])

        version_spec = plan.params['version']
        if version_spec in ('unknown', 'nightly'):
            return self._install_git(node_id, version_spec, plan.params['repo_url'], no_deps, return_postinstall)

        node_info = plan.found
        if self.is_disabled(node_id, "cnr"):
            # enable and switch version if cnr is disabled (not specified version)
            res = self.unified_enable(node_id, "cnr")
            if not res.result:
                return res
            return self._cnr_switch_version(node_id, node_info, no_deps, return_postinstall)

        if self.is_enabled(node_id, "cnr"):
            return self._cnr_switch_version(node_id, node_info, no_deps, return_postinstall)

        if self.is_enabled(node_id, 'nightly'):
            # disable nightly nodes
            res = self.disable_for_replacement(node_id, os.path.join(get_default_custom_nodes_path(), node_id))
            if not res.result:
                return res

        res = self._cnr_install(node_id, node_info, no_deps, return_postinstall)
        if res.result:
            self.active_nodes[node_id] = version_spec, res.to_path

        return res

    async def dependency_changes(self, plan):
        """
        The installed pip packages that carrying out `plan` would move to another version, as the items of the result.

        `plan` is what check_install() answers for a request that it does not refuse. Only an install
        runs pip commands, and an enable or an install that skips the post install runs none. The
        start of ComfyUI that carries the install out runs every line of the requirements of the
        version that it installs. They are read
        from the files of that version, in a temporary folder, and the installer tells what each
        line would install, in one dry run for a line, as the install runs one line at a time.

        A line whose packages the installer does not tell without a build is not checked: it is in
        `not_checked` of the result, as {'requirement', 'reason'}, and the other lines are checked.
        manager_util.dry_run_install() says which lines those are.

        A line is checked against the packages installed now. The start runs it after the actions
        that are scheduled before this one and after the lines before it have changed the packages,
        leaves out a line that an earlier action of that start has run, and repairs some packages
        afterwards (`PIPFixer.fix_broken`), so what it leaves installed can differ. What the
        `install.py` of the nodepack installs is not known.

        A check that cannot be made is a result that failed.
        """
        if plan.kind != 'install' or plan.params['skip_post_install']:
            return ManagedResult('dependency-changes')
        return await asyncio.to_thread(self._dependency_changes, plan)

    def _dependency_changes(self, plan):
        result = ManagedResult('dependency-changes')
        node_id, version_spec = plan.params['id'], plan.params['version']

        folder = tempfile.mkdtemp(prefix='cm-dependency-changes-')
        try:
            source = os.path.join(folder, 'nodepack')
            if version_spec in ('unknown', 'nightly'):
                repo_url = plan.params['repo_url']
                if not is_valid_url(repo_url):
                    return result.fail(f"Invalid git url: {git_utils.url_without_credentials(repo_url)}")
                clone_url = git_utils.get_url_for_clone(repo_url)
                try:
                    # the files that an install would have: the last commit, and each submodule at the commit that it pins
                    git.Repo.clone_from(clone_url, source, depth=1, recurse_submodules=True, shallow_submodules=True).close()
                except git.GitCommandError as e:
                    return result.fail(failure_reason(e))
            else:
                try:
                    manager_downloader.download_url(plan.found.download_url, folder, 'nodepack.zip')
                    extracted = manager_util.extract_package_as_zip(os.path.join(folder, 'nodepack.zip'), source)
                except Exception as e:
                    return result.fail(f'Failed to get the archive: {node_id}@{version_spec}: {e}')
                if extracted is None:
                    return result.fail(f'Empty archive file: {node_id}@{version_spec}')

            requirements_path = os.path.join(source, 'requirements.txt')
            if os.path.islink(requirements_path) and not manager_util.is_inside(os.path.realpath(source), os.path.realpath(requirements_path)):
                return result.fail('requirements.txt is a link to a file outside the repository')
            if os.path.exists(requirements_path):
                installed = manager_util.renew_installed_packages()
                would_install = {}
                for line in manager_util.robust_readlines(requirements_path):
                    install_args = manager_util.pip_install_args(line, cm_global.pip_overrides)
                    if not install_args or is_blacklisted(install_args[0]):
                        continue
                    try:
                        of_the_line = manager_util.dry_run_install(install_args, source, get_default_custom_nodes_path())
                    except manager_util.NotChecked as e:
                        result.not_checked.append({'requirement': ' '.join(install_args), 'reason': str(e)})
                        continue
                    # one line at a time, as an install runs them: the version of a package that two lines install is that of the later line.
                    # pip spells the name as that version does, so the two can differ in more than the version.
                    for installs in of_the_line.items():
                        would_install[manager_util.normalize_pip_name(installs[0])] = installs
                result.items = manager_util.version_changes(dict(would_install.values()), installed)
            return result
        finally:
            manager_util.force_rmtree(folder)

    async def get_git_install_url(self, node_id, version_spec, channel, mode):
        custom_nodes = await self.get_custom_nodes(channel, mode)
        cnr = self.cnr_map.get(node_id) if version_spec == 'nightly' else None
        # An entry of the default channel with the name of a registry nodepack can be of another repository. A channel such as `forked` lists its fork under that name.
        if cnr is None or normalize_channel(channel) not in (None, DEFAULT_CHANNEL):
            node = custom_nodes.get(node_id)
            if node is not None:
                return node['files'][0] if version_spec == 'unknown' else node['repository']
        if cnr is not None and cnr.get('repository'):
            return cnr['repository']
        raise LookupError(f"Node '{node_id}@{version_spec}' not found in [{channel}, {mode}]")

    def _git_install_path(self, node_id):
        return os.path.abspath(os.path.join(get_default_custom_nodes_path(), node_id))

    def _install_git(self, node_id, version_spec, repo_url, no_deps=False, return_postinstall=False):
        to_path = self._git_install_path(node_id)

        replaced_version = None
        if version_spec == 'nightly':
            # disable cnr nodes
            if self.is_enabled(node_id, 'cnr'):
                replaced_version = self.get_cnr_active_version(node_id)
                res = self.disable_for_replacement(node_id, to_path)
                if not res.result:
                    return res

        res = self.repo_install(repo_url, to_path, no_deps=no_deps, return_postinstall=return_postinstall)
        if res.result:
            if version_spec == 'unknown':
                self.unknown_active_nodes[node_id] = repo_url, to_path
            elif version_spec == 'nightly':
                cnr_utils.generate_cnr_id(to_path, node_id)
                self.active_nodes[node_id] = 'nightly', to_path
        else:
            if replaced_version is not None and not os.path.lexists(to_path):
                self.unified_enable(node_id, replaced_version)
            return res

        return res.with_target(version_spec)

    async def check_reinstall(self, node_id, version_spec, channel=None, mode=None, repo_url=None):
        if 'comfyui-manager' in node_id.lower():
            return ManagedResult('skip').fail(f"ignored: installing '{node_id}'")

        params = {'id': node_id, 'version': version_spec, 'channel': channel, 'mode': mode, 'repo_url': repo_url}
        if version_spec in ('unknown', 'nightly'):
            if repo_url is None:
                try:
                    params['repo_url'] = await self.get_git_install_url(node_id, version_spec, channel, mode)
                except InvalidChannel as exc:
                    return ManagedResult('fail').fail(exc.reason)
                except LookupError as exc:
                    return ManagedResult('install').fail(str(exc))
            return Plan('reinstall', params)

        try:
            node_info = self._get_cnr_install_info(node_id, version_spec)
        except PermissionError as exc:
            return ManagedResult('install-cnr').fail(str(exc))
        if node_info is None or not node_info.download_url:
            return ManagedResult('install-cnr').fail(f'not available node: {node_id}@{version_spec}')
        return Plan('reinstall', params, node_info)

    async def reinstall_by_id(self, node_id, version_spec, channel=None, mode=None, no_deps=False, repo_url=None):
        plan = await self.check_reinstall(node_id, version_spec, channel, mode, repo_url)
        if not isinstance(plan, Plan):
            return plan

        repo_url, node_info = plan.params['repo_url'], plan.found
        if version_spec in ('unknown', 'nightly'):
            install_path = self._git_install_path(node_id)
        else:
            install_path = os.path.join(get_default_custom_nodes_path(), node_id)

        installations = self.invalid_installations_of(node_id)
        registry, unknown = self.registry_folders_of(node_id), self.unknown_folders_of(node_id)
        of_its_kind, of_the_other_kind = (unknown, registry) if version_spec == 'unknown' else (registry, unknown)
        replaced = list(dict.fromkeys([*of_its_kind, *(x.fullpath for x in installations)]))
        at_install_path = [install_path] if may_set_aside_install_path(install_path) else []
        in_the_way = [x for x in dict.fromkeys([*of_the_other_kind, *at_install_path]) if x not in replaced]
        held, archived = [], []
        try:
            for folder in replaced:
                if os.path.lexists(folder):
                    held.append((folder, set_aside(folder, REINSTALL_HOLDING_PLACE)))
            for folder in in_the_way:
                if os.path.lexists(folder):
                    archived.append((folder, set_aside(folder, REINSTALL_ARCHIVE)))
        except OSError as exc:
            return ManagedResult('reinstall').fail(reinstall_failure(node_id, exc, release_folders(held + archived)))
        moved = held + archived

        install_path_was_free = not os.path.lexists(install_path)

        try:
            self.forget_folders([*replaced, *in_the_way])
            for folder, place in moved:
                self.processed_install.discard(os.path.join(folder, 'install.py'))

            if version_spec in ('unknown', 'nightly'):
                result = self._install_git(node_id, version_spec, repo_url, no_deps)
            else:
                result = self._cnr_install(node_id, node_info, no_deps, clean_up=cleared_by_the_reinstall)
                if result.result:
                    self.active_nodes[node_id] = node_info.version, result.to_path
        except Exception as exc:
            result = ManagedResult('reinstall').fail(f'{exc.__class__.__name__}: {exc}')

        if result.result:
            for folder, place in held:
                delete_now(place)
                prune_place(place)
            for folder, place in archived:
                logging.warning(f"[ComfyUI-Manager] '{folder}' was in the way of the reinstall of '{node_id}' and was moved to "
                                f"'{os.path.join(place, os.path.basename(folder))}'.")
            return result

        if install_path_was_free and os.path.lexists(install_path):
            delete_now(install_path)
        stuck = release_folders(moved)
        for folder, place in moved:
            if os.path.join(place, os.path.basename(folder)) not in stuck:
                self.update_cache_at_path(folder)
        return result.fail(reinstall_failure(node_id, result.msg, stuck)) if moved else result


unified_manager = UnifiedManager()


def identify_node_pack_from_path(fullpath):
    module_name = os.path.basename(fullpath)
    if module_name.endswith('.git'):
        module_name = module_name[:-4]

    repo_url = git_utils.git_url(fullpath)
    if repo_url is None:
        # cnr
        cnr = cnr_utils.read_cnr_info(fullpath)
        if cnr is not None:
            return module_name, cnr['version'], cnr['original_name'], None

        return None
    else:
        # nightly or unknown
        cnr_id = cnr_utils.read_cnr_id(fullpath)
        commit_hash = git_utils.get_commit_hash(fullpath)

        aux_id = aux_id_of(repo_url)

        if cnr_id is not None:
            return module_name, commit_hash, cnr_id, aux_id
        else:
            return module_name, commit_hash, '', aux_id


def aux_id_of(url):
    return git_utils.normalize_to_github_id(url) or os.path.basename(url)


def unknown_node_id(url):
    name = os.path.basename(git_utils.normalize_url(url))
    return name[:-4] if name.endswith('.git') else name


def invalid_installation(node_package):
    if node_package.isValid():
        return None

    return InvalidInstallation(node_package.fullpath, node_package.id, cnr_utils.read_project_name(node_package.fullpath), node_package.is_enabled)


def set_aside(folder, into):
    if is_link(folder):
        raise OSError(f"{folder} is a link, which a reinstall does not replace")

    place = os.path.join(disabled_subfolder(extract_base_custom_nodes_dir(folder), into), uuid.uuid4().hex)
    os.makedirs(place)
    try:
        os.rename(folder, os.path.join(place, os.path.basename(folder)))
    except OSError:
        prune_place(place)
        raise

    return place


def may_set_aside_install_path(path):
    root = os.path.normcase(os.path.realpath(get_default_custom_nodes_path()))
    target = os.path.normcase(os.path.realpath(path))
    if target == root or 'comfyui-manager' in os.path.basename(target).lower():
        return False
    try:
        return os.path.commonpath([root, target]) == root
    except ValueError:  # another drive
        return False


def release_folders(moved):
    stuck = []
    for folder, place in reversed(moved):
        kept = os.path.join(place, os.path.basename(folder))
        try:
            os.rename(kept, folder)
        except OSError:
            stuck.append(kept)
            continue
        prune_place(place)

    return stuck


def reinstall_failure(node_id, reason, stuck):
    if stuck:
        return (f"Failed to reinstall '{node_id}': {reason}. "
                f"Its previous installation could not be put back and is kept in {', '.join(stuck)}")

    return f"Failed to reinstall '{node_id}', so its previous installation was kept: {reason}"


def cleared_by_the_reinstall(node_id, install_path):
    pass


def delete_now(path):
    try:
        rmtree(path)
    except Exception as exc:
        logging.warning(f"[ComfyUI-Manager] The reinstall could not delete '{path}': {exc}")


def prune_place(place):
    holding_place_or_archive = os.path.dirname(place)
    disabled_dir = os.path.dirname(holding_place_or_archive)
    for path in (place, holding_place_or_archive, disabled_dir):
        try:
            os.rmdir(path)
        except OSError:
            pass


def flag_invalid_installation(row, node_id):
    invalid = unified_manager.invalid_installations_of(node_id)
    if invalid and unified_manager.has_no_valid_installation(node_id):
        row['invalid-installation'] = True
        row['state'] = 'enabled' if any(x.enabled for x in invalid) else 'disabled'


def installed_pack_entry(fullpath, enabled):
    info = identify_node_pack_from_path(fullpath)
    if info is not None:
        return info[0], { 'ver': info[1], 'cnr_id': info[2], 'aux_id': info[3], 'enabled': enabled }

    installation = invalid_installation(InstalledNodePackage.from_fullpath(fullpath, unified_manager.resolve_from_path)) if os.path.isdir(fullpath) else None
    if installation is not None:
        pack_id = unified_manager.invalid_pack_id(installation)
        names_a_registry_id = installation.project_name or pack_id in unified_manager.cnr_map
        cnr_id = pack_id if names_a_registry_id else ''
        return os.path.basename(fullpath), { 'ver': 'unknown', 'cnr_id': cnr_id, 'aux_id': None, 'enabled': enabled, 'invalid_installation': True }

    return None


def add_installed_pack(res, entry):
    if entry is None:
        return

    name, pack = entry
    invalid_over_another_folder = name in res and pack.get('invalid_installation')
    if not invalid_over_another_folder:
        res[name] = pack


def installed_pack_entries():
    for x in get_custom_nodes_paths():
        for y in os.listdir(x):
            if y == '__pycache__' or y == '.disabled':
                continue

            fullpath = os.path.join(x, y)
            yield fullpath, installed_pack_entry(fullpath, not y.endswith('.disabled'))

        disabled_dirs = os.path.join(x, '.disabled')
        if os.path.exists(disabled_dirs):
            for y in os.listdir(disabled_dirs):
                if y == '__pycache__':
                    continue

                fullpath = os.path.join(disabled_dirs, y)
                yield fullpath, installed_pack_entry(fullpath, False)


def get_installed_node_packs():
    res = {}

    for _, entry in installed_pack_entries():
        add_installed_pack(res, entry)

    return res


def refresh_channel_dict():
    if channel_dict is None:
        get_channel_dict()
        

def get_channel_dict():
    global channel_dict
    global valid_channels

    if channel_dict is None:
        channel_dict = {}

        if not os.path.exists(manager_channel_list_path):
            shutil.copy(channel_list_template_path, manager_channel_list_path)

        with open(manager_channel_list_path, 'r') as file:
            channels = file.read()
            for x in channels.split('\n'):
                channel_info = x.split("::")
                if len(channel_info) == 2:
                    channel_url = normalize_channel_url(channel_info[1])
                    channel_dict[channel_info[0]] = channel_url
                    valid_channels.add(channel_url)

    return channel_dict


def get_channel_list():
    global channel_list

    if channel_list is None:
        channel_list = []
        for k, v in get_channel_dict().items():
            channel_list.append(f"{k}::{v}")

    return channel_list


class ManagerFuncs:
    def __init__(self):
        pass

    def is_flagged_install_allowed(self):
        # Server-scheduled restore children inherit only the resolved permission.
        return os.environ.get('_COMFYUI_MANAGER_CNR_ALLOW_FLAGGED', 'true') == 'true'

    def get_current_preview_method(self):
        return "none"

    def run_script(self, cmd, cwd='.', env=None):
        if len(cmd) > 0 and cmd[0].startswith("#"):
            print(f"[ComfyUI-Manager] Unexpected behavior: `{cmd}`")
            return 0

        subprocess.check_call(cmd, cwd=cwd, env={**get_script_env(), **(env or {})})

        return 0


manager_funcs = ManagerFuncs()


#: The keys `write_config()` owns in `config.ini`'s `[default]` section.
#: Anything else in the file - other keys, other sections - is hand-maintained
#: content that this function must carry through untouched.
#: `preview_method` is the one key that is NOT snapshot-backed: it is always
#: written from the live `manager_funcs.get_current_preview_method()`.
WRITTEN_CONFIG_KEYS = (
    'preview_method',
    'git_exe',
    'use_uv',
    'channel_url',
    'share_option',
    'bypass_ssl',
    'file_logging',
    'component_policy',
    'update_policy',
    'dependency_policy',
    'windows_selector_event_loop_policy',
    'model_download_by_agent',
    'downgrade_blacklist',
    'security_level',
    'network_mode',
    'db_mode',
    'allow_git_url_install',
    'allow_pip_install',
    'allow_flagged_nodepack_install',
)


class DirtyTrackingConfig(dict):
    """Config mapping that records which keys were changed after it was built.

    `write_config()` must persist ONLY the setting a caller actually changed,
    otherwise it re-writes the other keys from the process-lifetime startup
    snapshot and silently reverts whatever the user hand-edited in the
    meantime. Every settings caller mutates the cached config the same way -
    a subscript assignment such as `get_config()['db_mode'] = mode` - so
    recording `__setitem__` is what makes "only what changed" knowable.
    `update()` is covered too, so a future caller written that way cannot
    lose its change silently.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.dirty_keys = set()

    def __setitem__(self, key, value):
        self.dirty_keys.add(key)
        super().__setitem__(key, value)

    def update(self, *args, **kwargs):
        incoming = dict(*args, **kwargs)
        self.dirty_keys.update(incoming)
        super().update(incoming)


def write_config():
    """Persist changed Manager settings without clobbering the rest of the file.

    The write starts from what is CURRENTLY on disk and overlays only the keys
    a caller actually changed (tracked by `DirtyTrackingConfig`) plus the live
    `preview_method`. Consequences, in the order users notice them:

      - a value hand-edited while the server is up is no longer reverted by an
        unrelated settings change;
      - keys this function does not own (`http_channel_enabled`,
        `default_cache_as_channel_url`, anything a user added) survive;
      - sections other than `[default]` survive.

    Reads still come from the startup snapshot until the process restarts, so
    the "stop -> edit -> start" advice in the install-denial messages stays
    correct; what changes is that the edit is no longer destroyed in between.
    """
    config = configparser.ConfigParser(strict=False, interpolation=None)
    try:
        loaded = config.read(manager_config_path)
    except Exception as e:
        # An unparsable config.ini must not make a settings change raise. Fall
        # back to the pre-merge behaviour and rewrite the file from scratch.
        logging.warning(f"[ComfyUI-Manager] '{manager_config_path}' could not be parsed ({e}); rewriting it from the current settings.")
        config = configparser.ConfigParser(strict=False, interpolation=None)
    else:
        # `read()` opens each filename inside its own `try/except OSError` and
        # SKIPS the ones it could not open, so a file that exists but denies
        # reads comes back as a normal return with an EMPTY parser - not as the
        # exception handled above. Merging from that parser would find no
        # `[default]`, fall into the bootstrap branch below, and rewrite the
        # file from defaults: every foreign key and every other section gone,
        # with the settings change still reporting success.
        #
        # A write that cannot see the current contents has nothing to merge
        # onto, so refuse it and leave the file alone. The caller surfaces the
        # error (the settings endpoint answers 500), which is what the same
        # permission problem already does when writes are denied too.
        if not loaded and os.path.exists(manager_config_path):
            raise OSError(f"'{manager_config_path}' exists but could not be read; refusing to overwrite it with default settings. Fix the file's permissions, then retry.")

    cached = get_config()

    if config.has_section('default'):
        # Ordinary settings change: persist only what this caller changed.
        # The `getattr` fallback covers a `cached_config` that is a plain dict
        # (nothing in this tree does that - it is here so a caller that
        # bypasses get_config() degrades to the old full rewrite rather than
        # writing nothing at all).
        changed_keys = getattr(cached, 'dirty_keys', set(WRITTEN_CONFIG_KEYS))
        # Intersecting with WRITTEN_CONFIG_KEYS means a key this function does
        # not own is NOT persisted even when a caller dirties it - unchanged
        # from before, since those keys were never written either. Two such
        # keys are live in the config today (`http_channel_enabled`,
        # `default_cache_as_channel_url`): an endpoint that wants to persist
        # one must add it to WRITTEN_CONFIG_KEYS, or the write will silently
        # do nothing.
        keys = [key for key in WRITTEN_CONFIG_KEYS if key in changed_keys]
    else:
        # Bootstrap: no `[default]` on disk (fresh install - the caller at
        # manager_server.py:2098 is guarded by `if not os.path.exists`), or a
        # file that could not be parsed. Seed the full default set.
        config['default'] = {}
        keys = list(WRITTEN_CONFIG_KEYS)

    updates = {key: cached[key] for key in keys}
    # `preview_method` is written on EVERY write, from the live value rather
    # than from disk - it is the one setting the running process, not the
    # file, is authoritative for. So it is also the one key a hand edit does
    # not survive; that is unchanged behaviour, not a gap in the merge.
    updates['preview_method'] = manager_funcs.get_current_preview_method()

    section = config['default']
    for key, value in updates.items():
        # Sanitize to prevent CRLF injection. Applied to the values written
        # here; values already on disk are carried through verbatim, so the
        # merge cannot corrupt hand-maintained content.
        section[key] = str(value).replace('\r', '').replace('\n', '').replace('\x00', '')

    directory = os.path.dirname(manager_config_path)
    if not os.path.exists(directory):
        os.makedirs(directory)

    with open(manager_config_path, 'w') as configfile:
        config.write(configfile)

    # The write succeeded, so these keys now MATCH the file and are no longer
    # pending changes. Without this the set is add-only: a key the user once
    # changed through the UI stays dirty for the life of the process, and the
    # next unrelated write overlays its stale cached value back over whatever
    # the user has hand-edited since - the same clobber this function exists to
    # remove, just deferred by one settings change.
    #
    # Discard exactly the keys THIS write persisted, never the whole set: a
    # caller may have dirtied a key that was not selected here - one this
    # function does not own, and therefore one it never persists at all (the
    # WRITTEN_CONFIG_KEYS note above). That marker is not this write's to
    # drop; `clear()` would lose it. The hasattr guard mirrors the `getattr`
    # above, for a cache that is a plain dict.
    if hasattr(cached, 'dirty_keys'):
        cached.dirty_keys.difference_update(keys)


SETTING_VALUES = {
    'security_level': ('normal', 'strong', 'normal-', 'weak'),
    'network_mode': ('public', 'private', 'offline'),
    'db_mode': ('cache', 'local', 'remote'),
    'update_policy': ('stable-comfyui', 'nightly-comfyui'),
    'component_policy': ('workflow', 'higher', 'mine'),
    'dependency_policy': ('none', 'ask'),
}


def read_config():
    try:
        config = configparser.ConfigParser(strict=False, interpolation=None)
        config.read(manager_config_path)
        default_conf = config['default']

        def get_bool(key, default_value):
            return default_conf[key].lower() == 'true' if key in default_conf else False

        manager_util.use_uv = default_conf['use_uv'].lower() == 'true' if 'use_uv' in default_conf else False
        manager_util.bypass_ssl = get_bool('bypass_ssl', False)

        result = {
                    'http_channel_enabled': get_bool('http_channel_enabled', False),
                    'preview_method': default_conf.get('preview_method', manager_funcs.get_current_preview_method()).lower(),
                    # read as written: a path of Windows may hold a `%`, which the parser takes as the start of a reference
                    'git_exe': default_conf.get('git_exe', '', raw=True),
                    'use_uv': get_bool('use_uv', False),
                    'channel_url': normalize_channel_url(default_conf.get('channel_url', DEFAULT_CHANNEL)),
                    'default_cache_as_channel_url': get_bool('default_cache_as_channel_url', False),
                    'share_option': default_conf.get('share_option', 'all').lower(),
                    'bypass_ssl': get_bool('bypass_ssl', False),
                    'file_logging': get_bool('file_logging', True),
                    'component_policy': default_conf.get('component_policy', 'workflow').lower(),
                    'update_policy': default_conf.get('update_policy', 'stable-comfyui').lower(),
                    'dependency_policy': default_conf.get('dependency_policy', 'none').lower(),
                    'windows_selector_event_loop_policy': get_bool('windows_selector_event_loop_policy', False),
                    'model_download_by_agent': get_bool('model_download_by_agent', False),
                    'downgrade_blacklist': default_conf.get('downgrade_blacklist', '').lower(),
                    'network_mode': default_conf.get('network_mode', 'public').lower(),
                    'security_level': default_conf.get('security_level', 'normal').lower(),
                    'db_mode': default_conf.get('db_mode', 'cache').lower(),
                    'allow_git_url_install': get_bool('allow_git_url_install', False),
                    'allow_pip_install': get_bool('allow_pip_install', False),
                    'allow_flagged_nodepack_install': get_bool('allow_flagged_nodepack_install', False),
               }

        for key, values in SETTING_VALUES.items():
            default = values[0]
            if result[key] not in values:
                logging.warning(f"[ComfyUI-Manager] {key} = {result[key]!r} in config.ini is not valid; '{default}' is used.")
                result[key] = default

        return result

    except Exception as e:
        if os.path.exists(manager_config_path):
            logging.warning(f"[ComfyUI-Manager] '{manager_config_path}' could not be read ({e!r}); the default settings are used.")

        import importlib.util
        # temporary disable `uv` on Windows by default (https://github.com/Comfy-Org/ComfyUI-Manager/issues/1969)
        manager_util.use_uv = importlib.util.find_spec("uv") is not None and platform.system() != "Windows"
        manager_util.bypass_ssl = False

        result = {
            'http_channel_enabled': False,
            'preview_method': manager_funcs.get_current_preview_method(),
            'git_exe': '',
            'use_uv': manager_util.use_uv,
            'channel_url': DEFAULT_CHANNEL,
            'default_cache_as_channel_url': False,
            'share_option': 'all',
            'bypass_ssl': manager_util.bypass_ssl,
            'file_logging': True,
            'component_policy': 'workflow',
            'update_policy': 'stable-comfyui',
            'dependency_policy': 'none',
            'windows_selector_event_loop_policy': False,
            'model_download_by_agent': False,
            'downgrade_blacklist': '',
            'network_mode': 'public',   # public | private | offline
            'security_level': 'normal', # strong | normal | normal- | weak
            'db_mode': 'cache',         # local | cache | remote
            'allow_git_url_install': False,
            'allow_pip_install': False,
            'allow_flagged_nodepack_install': False,
        }
        return result


def get_config():
    global cached_config

    if cached_config is None:
        cached_config = DirtyTrackingConfig(read_config())
        if cached_config['http_channel_enabled']:
            print("[ComfyUI-Manager] Warning: http channel enabled, make sure server in secure env")

    return cached_config


def get_remote_name(repo):
    available_remotes = [remote.name for remote in repo.remotes]
    if 'origin' in available_remotes:
        return 'origin'
    elif 'upstream' in available_remotes:
        return 'upstream'
    elif len(available_remotes) > 0:
        return available_remotes[0]

    if not available_remotes:
        print(f"[ComfyUI-Manager] No remotes are configured for this repository: {repo.working_dir}")
    else:
        print(f"[ComfyUI-Manager] Available remotes in '{repo.working_dir}': ")
        for remote in available_remotes:
            print(f"- {remote}")

    return None


def comfyui_remote_name(repo):
    master = next((head for head in repo.heads if head.name == 'master'), None)
    tracking_branch = master.tracking_branch() if master is not None else None
    return tracking_branch.remote_name if tracking_branch is not None else get_remote_name(repo)


def switch_to_default_branch(repo, remote_name):
    try:
        if remote_name is None:
            return False

        default_branch = repo.git.symbolic_ref(f'refs/remotes/{remote_name}/HEAD').replace(f'refs/remotes/{remote_name}/', '')
        repo.git.checkout(default_branch)
        return True
    except:
        # try checkout master
        # try checkout main if failed
        try:
            repo.git.checkout(repo.heads.master)
            return True
        except:
            try:
                if remote_name is not None:
                    repo.git.checkout('-b', 'master', f'{remote_name}/master')
                    return True
            except:
                try:
                    repo.git.checkout(repo.heads.main)
                    return True
                except:
                    try:
                        if remote_name is not None:
                            repo.git.checkout('-b', 'main', f'{remote_name}/main')
                            return True
                    except:
                        pass

    print("[ComfyUI Manager] Failed to switch to the default branch")
    return False


install_scripts_lock = threading.Lock()


def reserve_script(repo_path, install_cmds):
    if not os.path.exists(manager_startup_script_path):
        os.makedirs(manager_startup_script_path)

    script_path = os.path.join(manager_startup_script_path, "install-scripts.txt")
    with install_scripts_lock, open(script_path, "a", encoding="utf-8") as file:
        obj = [repo_path] + install_cmds
        file.write(f"{obj}\n")


def folder_key(folder):
    return os.path.normcase(os.path.abspath(folder))


def is_lazy_delete_of(line, fullpath):
    try:
        _, kind, path = ast.literal_eval(line)
        return kind == "#LAZY-DELETE-NODEPACK" and folder_key(path) == folder_key(fullpath)
    except (SyntaxError, ValueError, TypeError):
        return False


def cancel_lazy_delete(fullpath):
    script_path = os.path.join(manager_startup_script_path, "install-scripts.txt")
    try:
        with install_scripts_lock:
            with open(script_path, encoding="utf-8", errors="surrogateescape", newline="") as file:
                lines = file.readlines()
            kept = [line for line in lines if not is_lazy_delete_of(line, fullpath)]
            if len(kept) < len(lines):
                write_atomically(script_path, lambda file: file.writelines(kept), errors="surrogateescape", newline="")
    except FileNotFoundError:
        pass


def take_back_put_off_deletion(outcome):
    for folder in outcome.kept_folders:
        cancel_lazy_delete(folder)


def put_off_deletions():
    try:
        with open(os.path.join(manager_startup_script_path, "install-scripts.txt"), encoding="utf-8", errors="surrogateescape") as file:
            lines = file.readlines()
    except FileNotFoundError:
        return set()

    folders = set()
    for line in lines:
        try:
            _, kind, path = ast.literal_eval(line)
        except (SyntaxError, ValueError, TypeError):
            continue
        if kind == "#LAZY-DELETE-NODEPACK":
            folders.add(folder_key(path))
    return folders


def forget_lazy_delete(fullpath):
    try:
        cancel_lazy_delete(fullpath)
    except OSError as e:
        logging.warning(f"[ComfyUI-Manager] A deletion of '{fullpath}' that was put off to the restart could not be taken back, so it may still be scheduled: {e}")


def try_rmtree(title, fullpath):
    if not os.path.lexists(fullpath):
        forget_lazy_delete(fullpath)
        return True

    try:
        manager_util.force_rmtree(fullpath)
    except Exception as e:
        logging.warning(f"[ComfyUI-Manager] An error occurred while deleting '{fullpath}', so it has been scheduled for deletion upon restart.\nEXCEPTION: {e}")
        forget_lazy_delete(fullpath)
        reserve_script(title, ["#LAZY-DELETE-NODEPACK", fullpath])
        return False

    forget_lazy_delete(fullpath)
    return True


def try_install_script(url, repo_path, install_cmd):
    requirement = manager_util.pip_install_requirement(install_cmd)
    if requirement is not None and is_blacklisted(requirement):
        print(f"[ComfyUI-Manager] skip black listed pip installation: '{requirement}'")
        return True

    if manager_util.is_reinstall(install_cmd):
        code = manager_util.reinstall(install_cmd, lambda cmd: manager_funcs.run_script(cmd, cwd=repo_path))
    else:
        print(f"\n## ComfyUI-Manager: EXECUTE => {install_cmd}")
        code = manager_funcs.run_script(install_cmd, cwd=repo_path)

    if platform.system() != "Windows":
        try:
            if not os.environ.get('__COMFYUI_DESKTOP_VERSION__') and comfy_ui_commit_datetime.date() < comfy_ui_required_commit_datetime.date():
                print("\n\n###################################################################")
                print(f"[WARN] ComfyUI-Manager: Your ComfyUI version ({comfy_ui_revision})[{comfy_ui_commit_datetime.date()}] is too old. Please update to the latest version.")
                print("[WARN] The extension installation feature may not work properly in the current installed ComfyUI version on Windows environment.")
                print("###################################################################\n\n")
        except:
            pass

    if code != 0:
        if url is None:
            url = os.path.dirname(repo_path)
        print(f"install script failed: {url}")
        return False

    return True


# use subprocess to avoid file system lock by git (Windows)
def __win_check_git_update(path):
    command = [sys.executable, git_script_path, "--fetch", path]

    new_env = get_script_env()
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=get_default_custom_nodes_path(), env=new_env)
    output, error_output = process.communicate()
    output = output.decode('utf-8', errors='replace').strip()
    error_output = error_output.decode('utf-8', errors='replace').strip()
    if error_output:
        output = f"{output}\n{error_output}" if output else error_output

    if 'detected dubious' in output:
        # fix and try again
        safedir_path = path.replace('\\', '/')
        try:
            print(f"[ComfyUI-Manager] Try fixing 'dubious repository' error on '{safedir_path}' repo")
            process = subprocess.Popen(['git', 'config', '--global', '--add', 'safe.directory', safedir_path], env=new_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            config_output, _ = process.communicate()

            process = subprocess.Popen(command, env=new_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            output, error_output = process.communicate()
            output = output.decode('utf-8', errors='replace').strip()
            error_output = error_output.decode('utf-8', errors='replace').strip()
            if error_output:
                output = f"{output}\n{error_output}" if output else error_output
        except Exception:
            print('[ComfyUI-Manager] failed to fixing')

        if 'detected dubious' in output:
            print(f'\n[ComfyUI-Manager] Failed to fixing repository setup. Please execute this command on cmd: \n'
                  f'-----------------------------------------------------------------------------------------\n'
                  f'git config --global --add safe.directory "{safedir_path}"\n'
                  f'-----------------------------------------------------------------------------------------\n')

    if "CUSTOM NODE CHECK: True" in output:
        process.wait()
        return True, True
    elif "CUSTOM NODE CHECK: False" in output:
        process.wait()
        return False, True
    else:
        print(f"\x1b[2K\rFetch error: {path}")
        print(f"\n{output}\n")
        process.wait()
        return False, True


def __win_check_git_pull(path):
    command = [sys.executable, git_script_path, "--pull", path]
    process = subprocess.Popen(command, env=get_script_env(), cwd=get_default_custom_nodes_path())
    if process.wait() != 0:
        raise ValueError(f"Failed to pull: {path}")


def execute_install_script(url, repo_path, no_deps=False):
    install_script_path = os.path.join(repo_path, "install.py")
    requirements_path = os.path.join(repo_path, "requirements.txt")

    if os.path.exists(requirements_path) and not no_deps:
        print("Install: pip packages")
        pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, manager_files_path if manager_migration.has_system_user_api() else None)
        for line in manager_util.read_requirements_lines(requirements_path):
            install_args = manager_util.pip_install_args(line, cm_global.pip_overrides)
            if install_args:
                try_install_script(url, repo_path, manager_util.make_pip_cmd(["install", *install_args]))
        pip_fixer.fix_broken()

    if os.path.exists(install_script_path):
        print("Install: install script")
        install_cmd = [sys.executable, "install.py"]
        try_install_script(url, repo_path, install_cmd)

    return True


def git_repo_update_check_with(path):
    """

    fetch git custom node and perform update check

    :param path: path to git custom node
    :return: update state * success
    """
    orig_print(f"\x1b[2K\rFetching: {path}", end='')

    # Check if the path is a git repository
    if not os.path.exists(os.path.join(path, '.git')):
        raise ValueError(f'[ComfyUI-Manager] Not a valid git repository: {path}')

    if platform.system() == "Windows":
        return __win_check_git_update(path)
    else:
        # Fetch the latest commits from the remote repository
        repo = git.Repo(path)

        remote_name = get_remote_name(repo)

        if remote_name is None:
            raise ValueError(f"No remotes are configured for this repository: {path}")

        remote = repo.remote(name=remote_name)

        if repo.head.is_detached:
            remote.fetch()
            return True, True  # detached branch is treated as updatable

        # Get the current commit hash
        commit_hash = repo.head.commit.hexsha

        remote.fetch()

        # Get commit hash of the remote branch
        current_branch = repo.active_branch
        branch_name = current_branch.name

        if f'{remote_name}/{branch_name}' in repo.refs:
            remote_commit_hash = repo.refs[f'{remote_name}/{branch_name}'].object.hexsha
        else:
            return True, True  # Assuming there's an update if it's not the default branch.

        # Compare the commit hashes to determine if the local repository is behind the remote repository
        if commit_hash != remote_commit_hash:
            # Get the commit dates
            commit_date = repo.head.commit.committed_datetime
            remote_commit_date = repo.refs[f'{remote_name}/{branch_name}'].object.committed_datetime

            # Compare the commit dates to determine if the local repository is behind the remote repository
            if commit_date < remote_commit_date:
                repo.close()
                return True, True

        repo.close()

    return False, True


class GitProgress(RemoteProgress):
    def __init__(self):
        super().__init__()
        self.pbar = tqdm()

    def update(self, op_code, cur_count, max_count=None, message=''):
        self.pbar.total = max_count
        self.pbar.n = cur_count
        self.pbar.pos = 0
        self.pbar.refresh()


def is_valid_url(url):
    # Check for HTTP/HTTPS URL format
    try:
        result = urlparse(url)
        if all([result.scheme, result.netloc]):
            return True
    except ValueError:
        # what cannot be parsed, as a host with a bracket that is not closed, is not such a url
        pass

    # Check for SSH git URL format
    pattern = re.compile(r"^(.+@|ssh://).+:.+$")
    if pattern.match(url):
        return True
    return False


# what comes before the path of a git url: `https://user:token@host/`, `ssh://git@host/` or `git@host:`
# (a repository served at the root of its host, `https://user:token@host`, has no path at all)
_GIT_URL_HOST_PATTERN = re.compile(r'^(?:[A-Za-z][A-Za-z0-9+.-]*://[^/]*(?:/|$)|[^/@:]+@[^/@:]+:)')


def extract_url_and_commit_id(s):
    # the '@' of a user, as in `git@github.com:owner/repo.git`, is not the one that names a commit
    host = _GIT_URL_HOST_PATTERN.match(s)
    start = host.end() if host else 0
    index = s.rfind('@', start)
    if index == -1:
        return (s, '')
    else:
        return (s[:index], s[index+1:])

def unwrapped_stderr(error):
    return error.stderr.strip().removeprefix("stderr: '").removesuffix("'")


def common_suffix_length(text, other):
    count = 0
    while count < min(len(text), len(other)) and text[-1 - count].lower() == other[-1 - count].lower():
        count += 1
    return count


def strip_login_before_host(reason, url):
    authority = re.split('[/?#]', url.partition('://')[2], maxsplit=1)[0]
    login, _, host = authority.rpartition('@')
    if not login:
        return reason

    kept, start = [], 0
    for at in re.finditer('@(?=' + re.escape(re.sub(r':[0-9]*$', '', host)) + ')', reason, flags=re.IGNORECASE):
        before = reason[start:at.start()]
        login_tail = max(common_suffix_length(before, login), common_suffix_length(before, unquote(login)))
        if login_tail:
            kept.append(before[:-login_tail])
            start = at.end()
    return ''.join(kept) + reason[start:]


def failure_reason(error, clone_progress=None, urls=()):
    git_lines = list(clone_progress.error_lines) if clone_progress else []
    if isinstance(error, git.GitCommandError):
        git_lines += [line.strip() for line in unwrapped_stderr(error).splitlines() if line.strip()]
    why_git_failed = next((line for line in git_lines if line.startswith(('fatal:', 'error:'))), None)
    last_git_line = git_lines[-1] if git_lines else None
    first_error_line = str(error).strip().split('\n')[0]
    reason = why_git_failed or last_git_line or first_error_line or "The terminal log has the reason."
    for url in filter(None, urls):
        reason = strip_login_before_host(reason, url)
    return re.sub(r"(https?://)[^\s/]*@", r"\1", reason, flags=re.IGNORECASE)


def same_repository(url, other):
    def plain(url):
        return git_utils.normalize_url(git_utils.url_without_credentials(url).removesuffix('/')).removesuffix('.git')

    return plain(url) == plain(other)


async def check_gitclone_install(url):
    await unified_manager.reload('cache')
    await unified_manager.get_custom_nodes('default', 'cache')

    if not is_valid_url(url):
        return None, ManagedResult('install-git').fail(f"Invalid git url: '{url}'")

    repo_url = url.removesuffix("/")

    cnr = unified_manager.get_cnr_by_repo(repo_url)
    if cnr:
        return cnr['id'], await unified_manager.check_install(cnr['id'], 'nightly', 'default', 'cache', repo_url=repo_url)

    # NOTE: Keep original name as possible if unknown node
    new_url, commit_id = extract_url_and_commit_id(repo_url)
    if commit_id != "":
        repo_url = new_url
    node_id = unknown_node_id(repo_url)

    installed = unified_manager.unknown_active_nodes.get(node_id)
    if commit_id == "" and installed is not None and installed[0] is not None and same_repository(installed[0], repo_url):
        return node_id, ManagedResult('skip').keeping(unified_manager.enabled_folders(node_id, 'unknown'))

    result = ManagedResult('install-git')
    repo_path = os.path.join(get_default_custom_nodes_path(), node_id)
    if os.path.exists(repo_path):
        return node_id, result.fail(f"Already exists: '{repo_path}'")

    for custom_nodes_dir in get_custom_nodes_paths():
        disabled_repo_path1 = os.path.join(custom_nodes_dir, '.disabled', node_id)
        disabled_repo_path2 = os.path.join(custom_nodes_dir, node_id+'.disabled')  # old style

        if os.path.exists(disabled_repo_path1):
            return node_id, result.fail(f"Already exists (disabled): '{disabled_repo_path1}'")

        if os.path.exists(disabled_repo_path2):
            return node_id, result.fail(f"Already exists (disabled): '{disabled_repo_path2}'")

    # an earlier install of the URL can have cloned it into a folder of another name
    installed = unified_manager.unknown_folders_of(node_id)
    if installed:
        return node_id, result.fail(f"Already exists: '{installed[0]}'")

    return node_id, Plan('install', {'id': node_id, 'version': 'unknown', 'url': url}, (repo_url, commit_id, repo_path))


async def gitclone_install(url_as_given, msg_prefix='', no_deps=False):
    url = git_utils.url_without_credentials(url_as_given)
    print(f"{msg_prefix}Install: {url}")

    node_id, plan = await check_gitclone_install(url)
    if not isinstance(plan, Plan):
        take_back_put_off_deletion(plan)
        return plan

    clone_progress = None
    try:
        if plan.kind == 'enable':
            return unified_manager.unified_enable(node_id, plan.params['version'])
        if 'url' not in plan.params:
            return unified_manager._install_git(node_id, 'nightly', plan.params['repo_url'], no_deps)

        url, commit_id, repo_path = plan.found
        print(f"CLONE into '{repo_path}'")

        # Clone the repository from the remote URL
        clone_url = git_utils.get_url_for_clone(url)
        credentials = git_utils.credentials_of(url_as_given)
        cancel_lazy_delete(repo_path)
        clone_progress = GitProgress()
        repo = git.Repo.clone_from(clone_url, repo_path, recursive=True, progress=clone_progress, env=git_utils.environment_with_credentials(credentials))
        if commit_id!= "":
            repo.git.checkout(commit_id)
            repo.git.submodule('update', '--init', '--recursive')

        repo.git.clear_cache()
        repo.close()

        execute_install_script(url, repo_path, no_deps=no_deps)
        print("Installation was successful.")
        return ManagedResult('install-git').with_target(repo_path)

    except Exception as e:
        traceback.print_exc()
        print(f"Install(git-clone) error[1]: {url} / {e}", file=sys.stderr)
        reason = failure_reason(e, clone_progress)
        return ManagedResult('install-git').fail(f"Install(git-clone)[1] error: {url} / {reason}", reason)


def undo_pull(repo, commit):
    repo.git.reset('--hard', commit)
    try:
        repo.git.submodule('update', '--recursive')
    except Exception:
        pass


def remove_new_files(repo, commit, untracked):
    """Remove the files of `commit` that are on disk untracked and not in `untracked`, and the folders that this empties."""
    of_commit = set(repo.git.ls_tree('-r', '--name-only', '-z', commit, with_exceptions=False).split('\0'))
    for path in (set(repo.untracked_files) & of_commit) - untracked:
        os.remove(os.path.join(repo.working_dir, path))
        folder = os.path.dirname(path)
        while folder and not os.listdir(os.path.join(repo.working_dir, folder)):
            os.rmdir(os.path.join(repo.working_dir, folder))
            folder = os.path.dirname(folder)


def git_pull(path):
    # Check if the path is a git repository
    if not os.path.exists(os.path.join(path, '.git')):
        raise ValueError('Not a git repository')

    # Pull the latest changes from the remote repository
    if platform.system() == "Windows":
        return __win_check_git_pull(path)
    else:
        repo = git.Repo(path)
        untracked = set(repo.untracked_files)

        stashed = False
        if repo.is_dirty():
            print(f"STASH: '{path}' is dirty.")
            stash = repo.git.rev_parse('--quiet', '--verify', 'refs/stash', with_exceptions=False)
            repo.git.stash()
            # git stashes nothing when the only change is the commit of a submodule
            stashed = repo.git.rev_parse('--quiet', '--verify', 'refs/stash', with_exceptions=False) != stash

        new_commit = None
        try:
            if repo.head.is_detached:
                if not switch_to_default_branch(repo, get_remote_name(repo)):
                    raise ValueError(f"Failed to switch to default branch while pulling: {path}")

            current_branch = repo.active_branch
            remote_name = current_branch.tracking_branch().remote_name
            commit_hash = repo.head.commit.hexsha
            new_commit = f'{remote_name}/{current_branch.name}'

            try:
                repo.git.pull('--ff-only')
            except git.GitCommandError:
                backup_name = f'backup_{time.strftime("%Y%m%d_%H%M%S")}'
                repo.create_head(backup_name)
                logging.info(f"[ComfyUI-Manager] Cannot fast-forward. Backup created: {backup_name}")
                repo.git.reset('--hard', new_commit)
                logging.info(f"[ComfyUI-Manager] Reset to {new_commit}")

            try:
                repo.git.submodule('update', '--init', '--recursive')
            except Exception:
                undo_pull(repo, commit_hash)
                raise
        except Exception as e:
            try:
                # a pull that stopped halfway leaves files of the new commit
                repo.git.reset('--hard')
                if new_commit:
                    remove_new_files(repo, new_commit, untracked)
                if stashed:
                    repo.git.stash('pop', '--index')
            except (git.GitCommandError, OSError):
                if stashed:
                    # git keeps a stash that does not fit; this takes its conflict markers out of the files
                    repo.git.reset('--hard')
                    raise ValueError(f"{failure_reason(e)} / The local changes are in the git stash of '{path}'") from e
            raise

        repo.close()

    return True


async def get_data_by_mode(mode, filename, channel_url=None):
    try:
        local_uri = os.path.join(manager_util.comfyui_manager_path, filename)

        if mode == "local":
            json_obj = await manager_util.get_data(local_uri)
        else:
            channel_url = normalize_channel(channel_url) or get_config()['channel_url']
            uri = channel_url + '/' + filename

            cache_uri = str(manager_util.simple_hash(uri))+'_'+filename
            cache_uri = os.path.join(manager_util.cache_dir, cache_uri)

            if get_config()['network_mode'] == 'offline':
                # offline network mode
                if os.path.exists(cache_uri):
                    json_obj = await manager_util.get_data(cache_uri)
                else:
                    local_uri = os.path.join(manager_util.comfyui_manager_path, filename)
                    if os.path.exists(local_uri):
                        json_obj = await manager_util.get_data(local_uri)
                    else:
                        json_obj = {}  # fallback
            else:
                # public network mode
                if mode == "cache" and manager_util.is_file_created_within_one_day(cache_uri):
                    json_obj = await manager_util.get_data(cache_uri)
                else:
                    json_obj = await manager_util.get_data(uri)
                    manager_util.write_cache_file(cache_uri, json_obj)
    except Exception as e:
        print(f"[ComfyUI-Manager] Due to a network error, switching to local mode.\n=> {filename}\n=> {e}")
        uri = os.path.join(manager_util.comfyui_manager_path, filename)
        json_obj = await manager_util.get_data(uri)

    return json_obj


def pip_install(packages):
    install_cmd = ['#FORCE'] + manager_util.make_pip_cmd(["install", '-U']) + packages
    reserve_script('..', install_cmd)


def rmtree(path):
    retry_count = 3

    while True:
        try:
            retry_count -= 1

            if platform.system() == "Windows":
                manager_funcs.run_script(['attrib', '-R', path + '\\*', '/S'])
            shutil.rmtree(path)
            forget_lazy_delete(path)

            return True

        except Exception as ex:
            print(f"ex: {ex}")
            time.sleep(3)

            if retry_count < 0:
                raise ex

            print(f"Uninstall retry({retry_count})")


def gitclone_uninstall(files):
    import os

    print(f"Uninstall: {files}")
    for url in files:
        if url.endswith("/"):
            url = url[:-1]
        try:
            for custom_nodes_dir in get_custom_nodes_paths():
                dir_name = os.path.splitext(os.path.basename(url))[0].replace(".git", "")
                dir_path = os.path.join(custom_nodes_dir, dir_name)

                # safety check
                if dir_path == '/' or dir_path[1:] == ":/" or dir_path == '':
                    print(f"Uninstall(git-clone) error: invalid path '{dir_path}' for '{url}'")
                    return False

                install_script_path = os.path.join(dir_path, "uninstall.py")
                disable_script_path = os.path.join(dir_path, "disable.py")
                if os.path.exists(install_script_path):
                    uninstall_cmd = [sys.executable, "uninstall.py"]
                    code = manager_funcs.run_script(uninstall_cmd, cwd=dir_path)

                    if code != 0:
                        print(f"An error occurred during the execution of the uninstall.py script. Only the '{dir_path}' will be deleted.")
                elif os.path.exists(disable_script_path):
                    disable_script = [sys.executable, "disable.py"]
                    code = manager_funcs.run_script(disable_script, cwd=dir_path)
                    if code != 0:
                        print(f"An error occurred during the execution of the disable.py script. Only the '{dir_path}' will be deleted.")

                if os.path.exists(dir_path):
                    rmtree(dir_path)
                elif os.path.exists(dir_path + ".disabled"):
                    rmtree(dir_path + ".disabled")
        except Exception as e:
            print(f"Uninstall(git-clone) error: {url} / {e}", file=sys.stderr)
            return False

    print("Uninstallation was successful.")
    return True


def update_to_stable_comfyui(repo_path):
    repo = git.Repo(repo_path)
    repo.remotes[comfyui_remote_name(repo)].fetch()

    releases = [(parse_semver(tag.name), tag) for tag in repo.tags if parse_semver(tag.name)]
    if not releases:
        raise ValueError("No version tag of ComfyUI was found")

    tag_ref = max(releases, key=lambda release: release[0])[1]
    if repo.head.commit == tag_ref.commit:
        return "skip", tag_ref.name

    logging.info(f"[ComfyUI-Manager] Updating ComfyUI to {tag_ref.name}")
    repo.git.checkout(tag_ref.name)
    return 'updated', tag_ref.name


def update_path(repo_path):
    if not os.path.exists(os.path.join(repo_path, '.git')):
        raise ValueError('Not a git repository')

    repo = git.Repo(repo_path)

    is_switched = repo.head.is_detached
    tracking_branch = None if is_switched else repo.active_branch.tracking_branch()
    if tracking_branch is None:
        if not is_switched:
            print(f"[ComfyUI-Manager] There is no tracking branch ({repo.active_branch})")
        remote_name = comfyui_remote_name(repo)
    else:
        remote_name = tracking_branch.remote_name
    if remote_name is None:
        raise ValueError('No remote to update from')
    remote = repo.remote(name=remote_name)

    try:
        remote.fetch()
    except Exception as e:
        if 'detected dubious' not in str(e):
            raise

        print(f"[ComfyUI-Manager] Try fixing 'dubious repository' error on '{repo_path}' repository")
        safedir_path = repo_path.replace('\\', '/')
        subprocess.run(['git', 'config', '--global', '--add', 'safe.directory', safedir_path])
        try:
            remote.fetch()
        except Exception:
            print(f"\n[ComfyUI-Manager] Failed to fixing repository setup. Please execute this command on cmd: \n"
                  f"-----------------------------------------------------------------------------------------\n"
                  f'git config --global --add safe.directory "{safedir_path}"\n'
                  f"-----------------------------------------------------------------------------------------\n")
            raise

    before = repo.head.commit.hexsha
    if is_switched and not switch_to_default_branch(repo, remote_name):
        raise ValueError('Failed to switch to the default branch')

    try:
        branch_name = repo.active_branch.name
        if f'{remote_name}/{branch_name}' not in repo.refs:
            raise ValueError(f"No branch '{branch_name}' on the remote '{remote_name}'")

        if repo.head.commit.hexsha != repo.refs[f'{remote_name}/{branch_name}'].object.hexsha:
            git_pull(repo_path)
    except Exception:
        if is_switched:
            repo.git.checkout('--detach', before)
        raise

    if repo.head.commit.hexsha != before or is_switched:
        return "updated"
    else:
        return "skipped"


def installed_state_on_disk(url):
    repository = git_utils.normalize_url(url)
    holder = unified_manager.get_cnr_by_repo(url)
    name = unknown_node_id(url)
    states = set()
    for custom_nodes_dir in get_custom_nodes_paths():
        disabled_dir = os.path.join(custom_nodes_dir, '.disabled')
        if name:
            # the file system reads the name, so a folder that differs in case counts where it does there
            if os.path.isdir(os.path.join(custom_nodes_dir, name)):
                states.add('True')
            if os.path.isdir(os.path.join(disabled_dir, name)) or os.path.isdir(os.path.join(custom_nodes_dir, name + '.disabled')):
                states.add('Disabled')

        for parent in (custom_nodes_dir, disabled_dir):
            for folder in os.listdir(parent) if os.path.isdir(parent) else []:
                path = os.path.join(parent, folder)
                origin = git_utils.git_url(path)
                if origin is not None:
                    found = git_utils.normalize_url(origin) == repository
                else:
                    info = cnr_utils.read_cnr_info(path) if holder is not None else None
                    found = info is not None and info['id'] == holder['id']

                if found:
                    states.add('Disabled' if parent == disabled_dir or folder.endswith('.disabled') else 'True')

    return 'True' if 'True' in states else 'Disabled' if states else None


def lookup_customnode_by_url(data, target):
    for x in data['custom_nodes']:
        if target in x['files']:
            state = installed_state_on_disk(target)
            if state is not None:
                x['installed'] = state
                return x

    return None


def lookup_installed_custom_nodes_legacy(repo_name):
    base_paths = get_custom_nodes_paths()

    for base_path in base_paths:
        repo_path = os.path.join(base_path, repo_name)
        if os.path.exists(repo_path):
            return True, repo_path
        elif os.path.exists(repo_path + '.disabled'):
            return False, repo_path

    return None


def simple_check_custom_node(url):
    cnr = unified_manager.get_cnr_by_repo(url)
    node_id = cnr['id'] if cnr else unknown_node_id(url)
    if unified_manager.is_enabled(node_id):
        return 'installed'
    elif unified_manager.installed_folders_of(node_id):
        return 'disabled'

    return 'not-installed'


def fetch_git_node_packs(paths, on_fetched):
    print("Start fetching...", end="")

    def has_update(path):
        try:
            return git_repo_update_check_with(path)[0]
        except Exception:
            print(f"[ComfyUI-Manager] Failed to check state of the git nodepack: {path}")
            return False

    updatable = []
    with ThreadPoolExecutor(4) as executor:
        keys = {executor.submit(has_update, path): key for key, path in paths.items()}
        for done_count, future in enumerate(as_completed(keys), 1):
            if future.result():
                updatable.append(keys[future])
            on_fetched(done_count)

    print("\x1b[2K\rFetching done.")
    return updatable


def get_installed_pip_packages():
    try:
        # extract pip package infos
        cmd = manager_util.make_pip_cmd(['freeze'])
        pips = subprocess.check_output(cmd, text=True).split('\n')
    except Exception as e:
        logging.warning("[ComfyUI-Manager] Could not enumerate pip packages for snapshot: %s", e)
        return {}

    res = {}
    for x in pips:
        if x.strip() == "":
            continue

        if ' @ ' in x:
            spec_url = x.split(' @ ')
            res[spec_url[0]] = spec_url[1]
        else:
            res[x] = ""

    return res


async def get_current_snapshot(custom_nodes_only = False):
    await unified_manager.reload('cache')
    await unified_manager.get_custom_nodes('default', 'cache')

    # Get ComfyUI hash
    repo_path = comfy_path

    comfyui_commit_hash = None
    if not custom_nodes_only:
        if os.path.exists(os.path.join(repo_path, '.git')):
            repo = git.Repo(repo_path)
            comfyui_commit_hash = repo.head.commit.hexsha
        
    git_custom_nodes = {}
    cnr_custom_nodes = {}
    file_custom_nodes = []

    # Get custom nodes hash
    for custom_nodes_dir in get_custom_nodes_paths():
        paths = os.listdir(custom_nodes_dir)

        disabled_path = os.path.join(custom_nodes_dir, '.disabled')
        if os.path.exists(disabled_path):
            for x in os.listdir(disabled_path):
                paths.append(os.path.join(disabled_path, x))

        for path in paths:
            if path in ['.disabled', '__pycache__']:
                continue

            fullpath = os.path.join(custom_nodes_dir, path)

            if os.path.isdir(fullpath):
                is_disabled = path.endswith(".disabled") or os.path.basename(os.path.dirname(fullpath)) == ".disabled"

                try:
                    info = unified_manager.resolve_from_path(fullpath)

                    if info is None:
                        continue

                    if info['ver'] not in ['nightly', 'latest', 'unknown']:
                        if is_disabled:
                            continue  # don't restore disabled state of CNR node.

                        cnr_custom_nodes[info['id']] = info['ver']
                    else:
                        commit_hash = git_utils.get_commit_hash(fullpath)
                        url = git_utils.git_url(fullpath)
                        # of two clones of a repository, the enabled one is what a restore brings back
                        if is_disabled and url in git_custom_nodes:
                            continue
                        git_custom_nodes[url] = dict(hash=commit_hash, disabled=is_disabled)
                except:
                    print(f"Failed to extract snapshots for the nodepack '{path}'.")

            elif path.endswith('.py'):
                is_disabled = path.endswith(".py.disabled")
                filename = os.path.basename(path)
                item = {
                    'filename': filename,
                    'disabled': is_disabled
                }

                file_custom_nodes.append(item)

    pip_packages = None if custom_nodes_only else get_installed_pip_packages()

    return {
        'comfyui': comfyui_commit_hash,
        'git_custom_nodes': git_custom_nodes,
        'cnr_custom_nodes': cnr_custom_nodes,
        'file_custom_nodes': file_custom_nodes,
        'pips': pip_packages,
    }


async def save_snapshot_with_postfix(postfix, path=None, custom_nodes_only = False):
    if path is None:
        now = datetime.now()

        date_time_format = now.strftime("%Y-%m-%d_%H-%M-%S")
        file_name = f"{date_time_format}_{postfix}"

        path = os.path.join(manager_snapshot_path, f"{file_name}.json")
        saved_as = f"{file_name}.json"
    else:
        saved_as = path

    snapshot = await get_current_snapshot(custom_nodes_only)
    if path.endswith('.json'):
        with open(path, "w") as json_file:
            json.dump(snapshot, json_file, indent=4)

        return saved_as

    elif path.endswith('.yaml'):
        with open(path, "w") as yaml_file:
            snapshot = {'custom_nodes': snapshot}
            yaml.dump(snapshot, yaml_file, allow_unicode=True)

        return saved_as


def _repository_key(url):
    return git_utils.normalize_url(url).lower().rstrip('/').removesuffix('.git')


def prefer_recorded_extension(candidates, node_props, cnr_map=None):
    """Several packs register the same node type: the extension-node-map's
    order then decides and misattributes the node. The workflow records where
    each node came from, so prefer the candidate that matches (issue #2666):
    the registry id resolves through the CNR map's repository, and the github
    identity is compared directly."""
    if not node_props or len(candidates) <= 1:
        return candidates

    cnr_id = node_props.get('cnr_id')
    if cnr_id and cnr_map:
        repository = (cnr_map.get(cnr_id) or {}).get('repository')
        if repository:
            repository = _repository_key(str(repository))
            for candidate in candidates:
                if _repository_key(candidate) == repository:
                    return [candidate]

    aux_id = node_props.get('aux_id')
    if aux_id:
        want = _repository_key('https://github.com/' + str(aux_id).strip())
        for candidate in candidates:
            if _repository_key(candidate) == want:
                return [candidate]
    return candidates


def resolve_node_extension(node_name, node_props, rext_map, preemption_map, patterns, cnr_map=None):
    """Which extension provides `node_name`: the preemption map, the packs
    registering the type (disambiguated by the properties the workflow
    recorded for the node), then the node-name patterns."""
    ext = preemption_map.get(node_name)
    if ext is None:
        candidates = rext_map.get(node_name)
        if candidates is not None:
            ext = prefer_recorded_extension(candidates, node_props, cnr_map)[0]
    if ext is None:
        for pat_ext in patterns:
            if re.search(pat_ext[0], node_name):
                ext = pat_ext[1]
                break
    return ext


async def extract_nodes_from_workflow(filepath, mode='local', channel_url='default'):
    # prepare json data
    workflow = None
    if filepath.endswith('.json'):
        with open(filepath, "r", encoding="UTF-8", errors="ignore") as json_file:
            try:
                workflow = json.load(json_file)
            except:
                print(f"Invalid workflow file: {filepath}")
                exit(-1)

    elif filepath.endswith('.png'):
        from PIL import Image
        with Image.open(filepath) as img:
            if 'workflow' not in img.info:
                print(f"The specified .png file doesn't have a workflow: {filepath}")
                exit(-1)
            else:
                try:
                    workflow = json.loads(img.info['workflow'])
                except:
                    print(f"This is not a valid .png file containing a ComfyUI workflow: {filepath}")
                    exit(-1)

    if workflow is None:
        print(f"Invalid workflow file: {filepath}")
        exit(-1)

    # extract nodes
    used_nodes = {}   # node type -> distinct property records, one per instance

    def extract_nodes(sub_workflow):
        for x in sub_workflow['nodes']:
            node_name = x.get('type')

            # skip virtual nodes
            if node_name in ['Reroute', 'Note']:
                continue

            if node_name is not None and not (node_name.startswith('workflow/') or node_name.startswith('workflow>')):
                record = {}
                props = x.get('properties') if isinstance(x, dict) else None
                if isinstance(props, dict):
                    for k in ('cnr_id', 'aux_id'):
                        if props.get(k) and isinstance(props[k], str):
                            record[k] = props[k]
                records = used_nodes.setdefault(node_name, [])
                # two instances of a type registered by several packs may carry
                # different identities; each record is resolved, so neither
                # dependency is lost to whichever instance came last
                if record not in records:
                    records.append(record)

    if 'nodes' in workflow:
        extract_nodes(workflow)

        if 'extra' in workflow:
            if 'groupNodes' in workflow['extra']:
                for x in workflow['extra']['groupNodes'].values():
                    extract_nodes(x)

    # lookup dependent custom nodes
    ext_map = await get_data_by_mode(mode, 'extension-node-map.json', channel_url)

    rext_map = {}
    preemption_map = {}
    patterns = []
    for k, v in ext_map.items():
        if k == 'https://github.com/comfyanonymous/ComfyUI':
            for x in v[0]:
                if x not in preemption_map:
                    preemption_map[x] = []

                preemption_map[x] = k
            continue

        for x in v[0]:
            if x not in rext_map:
                rext_map[x] = []

            rext_map[x].append(k)

        if 'preemptions' in v[1]:
            for x in v[1]['preemptions']:
                if x not in preemption_map:
                    preemption_map[x] = []

                preemption_map[x] = k

        if 'nodename_pattern' in v[1]:
            patterns.append((v[1]['nodename_pattern'], k))

    # identify used extensions
    used_exts = set()
    unknown_nodes = set()

    for node_name, records in used_nodes.items():
        for node_props in records:
            ext = resolve_node_extension(node_name, node_props, rext_map, preemption_map, patterns, unified_manager.cnr_map)

            if ext == 'https://github.com/comfyanonymous/ComfyUI':
                pass
            elif ext is not None:
                used_exts.add(ext)
            else:
                unknown_nodes.add(node_name)

    return used_exts, unknown_nodes


def unzip(model_path):
    base_dir = os.path.dirname(model_path)
    filename = os.path.basename(model_path)
    target_dir = os.path.join(base_dir, filename[:-4])

    with zipfile.ZipFile(model_path, 'r') as zip_ref:
        os.makedirs(target_dir, exist_ok=True)
        zip_ref.extractall(target_dir)

    # Check if there's only one directory inside the target directory
    contents = os.listdir(target_dir)
    if len(contents) == 1 and os.path.isdir(os.path.join(target_dir, contents[0])):
        nested_dir = os.path.join(target_dir, contents[0])
        # Move each file and sub-directory in the nested directory up to the target directory
        for item in os.listdir(nested_dir):
            shutil.move(os.path.join(nested_dir, item), os.path.join(target_dir, item))
        # Remove the now empty nested directory
        os.rmdir(nested_dir)

    os.remove(model_path)


def map_to_unified_keys(json_obj):
    res = {}
    for k, v in json_obj.items():
        cnr = unified_manager.get_cnr_by_repo(k)
        if cnr:
            res[cnr['id']] = v
        else:
            res[k] = [v[0], dict(v[1], id=unknown_node_id(k))]

    return res


def aux_id_of_repository_holder(cnr):
    holder = unified_manager.get_cnr_by_repo(cnr['repository']) if cnr.get('repository') else None
    return aux_id_of(cnr['repository']) if holder is not None and holder['id'] == cnr['id'] else None


async def get_unified_total_nodes(channel, mode, regsitry_cache_mode='cache'):
    await unified_manager.reload(regsitry_cache_mode)

    res = await unified_manager.get_custom_nodes(channel, mode)

    # collect pure cnr ids (i.e. not exists in custom-node-list.json)
    # populate state/updatable field to non-pure cnr nodes
    cnr_ids = set(unified_manager.cnr_map.keys())
    for k, v in res.items():
        # resolve cnr_id from repo url
        files_in_json = v.get('files', [])
        cnr_id = None
        if len(files_in_json) == 1:
            cnr = unified_manager.get_cnr_by_repo(files_in_json[0])
            if cnr:
                cnr_id = cnr['id']

        if cnr_id is not None:
            # cnr or nightly version
            cnr_ids.discard(cnr_id)
            updatable = False
            cnr = unified_manager.cnr_map[cnr_id]
            v['aux_id'] = aux_id_of_repository_holder(cnr)

            if cnr_id in unified_manager.active_nodes:
                # installed
                v['state'] = 'enabled'
                if unified_manager.active_nodes[cnr_id][0] != 'nightly':
                    updatable = unified_manager.is_updatable(cnr_id)
                else:
                    updatable = False
                v['active_version'] = unified_manager.active_nodes[cnr_id][0]
                v['version'] = v['active_version']

                if cm_global.try_call(api="cm.is_import_failed_extension", name=unified_manager.active_nodes[cnr_id][1]):
                    v['import-fail'] = True

            elif cnr_id in unified_manager.cnr_inactive_nodes:
                # disabled
                v['state'] = 'disabled'
                cnr_ver = unified_manager.get_from_cnr_inactive_nodes(cnr_id)
                if cnr_ver is not None:
                    v['version'] = str(cnr_ver[0])
                else:
                    v['version'] = '0'

            elif cnr_id in unified_manager.nightly_inactive_nodes:
                # disabled
                v['state'] = 'disabled'
                v['version'] = 'nightly'
            else:
                # not installed
                v['state'] = 'not-installed'

            flag_invalid_installation(v, cnr_id)

            if 'version' not in v:
                v['version'] = cnr['latest_version']['version']

            v['update-state'] = 'true' if updatable else 'false'
        else:
            # unknown version
            v['version'] = 'unknown'
            if len(files_in_json) == 1:
                v['aux_id'] = aux_id_of(files_in_json[0])

            if unified_manager.is_enabled(k, 'unknown'):
                v['state'] = 'enabled'
                v['active_version'] = 'unknown'

                if cm_global.try_call(api="cm.is_import_failed_extension", name=unified_manager.unknown_active_nodes[k][1]):
                    v['import-fail'] = True

            elif unified_manager.is_disabled(k, 'unknown'):
                v['state'] = 'disabled'
            else:
                v['state'] = 'not-installed'

            flag_invalid_installation(v, k)

    # add items for pure cnr nodes
    if normalize_channel(channel) == DEFAULT_CHANNEL:
        # Don't show CNR nodes unless default channel
        for cnr_id in cnr_ids:
            cnr = unified_manager.cnr_map[cnr_id]
            author = cnr['publisher']['name']
            title = cnr['name']
            reference = f"https://registry.comfy.org/nodes/{cnr['id']}"
            repository = cnr.get('repository', '')
            install_type = "cnr"
            description = cnr.get('description', '')

            ver = None
            active_version = None
            updatable = False
            import_fail = None
            if cnr_id in unified_manager.active_nodes:
                # installed
                state = 'enabled'
                active_version = unified_manager.active_nodes[cnr['id']][0]
                updatable = active_version != 'nightly' and unified_manager.is_updatable(cnr_id)
                ver = active_version

                if cm_global.try_call(api="cm.is_import_failed_extension", name=unified_manager.active_nodes[cnr_id][1]):
                    import_fail = True

            elif cnr['id'] in unified_manager.cnr_inactive_nodes:
                # disabled
                state = 'disabled'
            elif cnr['id'] in unified_manager.nightly_inactive_nodes:
                # disabled
                state = 'disabled'
                ver = 'nightly'
            else:
                # not installed
                state = 'not-installed'

            if ver is None:
                ver = cnr['latest_version']['version']

            item = dict(author=author, title=title, reference=reference, repository=repository, install_type=install_type,
                        description=description, state=state, updatable=updatable, version=ver, aux_id=aux_id_of_repository_holder(cnr))

            item['update-state'] = 'true' if updatable else 'false'
            
            if active_version:
                item['active_version'] = active_version

            if import_fail:
                item['import-fail'] = True

            flag_invalid_installation(item, cnr_id)

            res[cnr_id] = item

    return res


def populate_github_stats(node_packs, json_obj_github):
    for k, v in node_packs.items():
        try:
            url = v['reference']
            if url in json_obj_github:
                v['stars'] = json_obj_github[url]['stars']
                v['last_update'] = json_obj_github[url]['last_update']
                v['trust'] = json_obj_github[url]['author_account_age_days'] > 600
            else:
                v['stars'] = -1
                v['last_update'] = -1
                v['trust'] = False
        except:
            logging.error(f"[ComfyUI-Manager] DB item is broken:\n{v}")


def populate_favorites(node_packs, json_obj_extras):
    favorites = set(json_obj_extras['favorites'])

    for k, v in node_packs.items():
        if v.get('version') != 'unknown':
            if k in favorites:
                v['is_favorite'] = True


async def restore_snapshot(snapshot_path, git_helper_extras=None):
    cloned_repos = []
    checkout_repos = []
    enabled_repos = []
    disabled_repos = []
    skip_node_packs = []
    switched_node_packs = []
    installed_node_packs = []
    failed = []

    def run_postinstall(res):
        try:
            return res.postinstall()
        except Exception:
            traceback.print_exc()
            return False

    def attempt(step, *args):
        try:
            return step(*args)
        except Exception as e:
            logging.error(f"[ComfyUI-Manager] {e}")
            return ManagedResult('fail').fail(str(e))

    def finish_clone(res, name, path, commit_hash):
        is_switched = repo_switch_commit(path, commit_hash)
        is_installed = run_postinstall(res)
        if is_switched is None:
            failed.append(f"{name}@{commit_hash}")
        elif not is_installed:
            failed.append(name)
        else:
            cloned_repos.append(name)

    await unified_manager.reload('cache')

    cnr_repo_map = {}
    for k, v in unified_manager.repo_cnr_map.items():
        cnr_repo_map[v['id']] = k

    print("Restore snapshot.")

    with open(snapshot_path, 'r', encoding="UTF-8") as snapshot_file:
        if snapshot_path.endswith('.json'):
            info = json.load(snapshot_file)
        elif snapshot_path.endswith('.yaml'):
            info = yaml.load(snapshot_file, Loader=yaml.SafeLoader)
            info = info['custom_nodes']

        if 'pips' in info and info['pips']:
            pips = info['pips']
        else:
            pips = {}

        # for cnr restore
        cnr_info = info.get('cnr_custom_nodes')
        if cnr_info is not None:
            # disable not listed cnr nodes
            todo_disable = []
            todo_checkout = []

            for k, v in unified_manager.active_nodes.items():
                if 'comfyui-manager' in k:
                    continue

                if v[0] != 'nightly':
                    if k not in cnr_info:
                        todo_disable.append(k)
                    else:
                        cnr_ver = cnr_info[k]
                        if v[0] != cnr_ver:
                            todo_checkout.append((k, cnr_ver))
                        else:
                            skip_node_packs.append(k)

            for x in todo_disable:
                if attempt(unified_manager.unified_disable, x, False).result:
                    disabled_repos.append(x)
                else:
                    failed.append(x)

            for x in todo_checkout:
                try:
                    ps = unified_manager.cnr_switch_version(x[0], x[1], no_deps=True, return_postinstall=False)
                except Exception as e:
                    ps = ManagedResult('switch-cnr').fail(str(e))
                if ps.action == 'switch-cnr' and ps.result:
                    switched_node_packs.append(f"{x[0]}@{x[1]}")
                elif ps.action == 'skip':
                    skip_node_packs.append(f"{x[0]}@{x[1]}")
                elif not ps.result:
                    failed.append(f"{x[0]}@{x[1]}")
                    logging.error(ps.msg)

            # Do not retry processed switches as fresh installs.
            checked_cnr = {node_id for node_id, _ in todo_checkout}
            for k, v in cnr_info.items():
                if 'comfyui-manager' in k or k in checked_cnr:
                    continue

                try:
                    ps = await unified_manager.install_by_id(k, version_spec=v, return_postinstall=True)
                except Exception as e:
                    ps = ManagedResult('install-cnr').fail(str(e))
                if not ps.result:
                    failed.append(f"{k}@{v}")
                    logging.error(ps.msg)
                elif not run_postinstall(ps):
                    failed.append(f"{k}@{v}")
                elif ps.action == 'install-cnr':
                    installed_node_packs.append(f"{k}@{v}")

        # for nightly restore
        _git_info = info.get('git_custom_nodes')
        git_info = {}

        # normalize github repo
        for k, v in _git_info.items():
            # robust filter out comfyui-manager while restoring snapshot
            if 'comfyui-manager' in k.lower():
                continue

            v.setdefault('hash', 'unknown')

            # Snapshots saved at a detached HEAD used to keep the newline that follows the hash.
            if isinstance(v.get('hash'), str):
                v['hash'] = v['hash'].strip()

            norm_k = git_utils.normalize_url(k)

            # a clone saved as disabled is left out: the restore then disables it, leaves it disabled or does not clone it.
            # A nodepack saved at a version of the registry has such a clone, which is restored when that version could not be
            cnr = unified_manager.get_cnr_by_repo(k)
            version = (cnr_info or {}).get(cnr['id']) if cnr is not None else None
            if version is None:
                if v.get('disabled'):
                    continue
            elif unified_manager.is_enabled(cnr['id'], 'cnr') and f"{cnr['id']}@{version}" not in failed:
                continue

            git_info[norm_k] = dict(v, clone_url=k if git_utils.goes_through_mirror_or_proxy(k) else norm_k)

        if git_info is not None:
            todo_disable = []
            todo_enable = []
            todo_checkout = []
            processed_urls = []

            for k, v in unified_manager.active_nodes.items():
                if 'comfyui-manager' in k:
                    continue

                if v[0] == 'nightly' and cnr_repo_map.get(k):
                    repo_url = cnr_repo_map.get(k)
                    normalized_url = git_utils.normalize_url(repo_url)

                    if normalized_url not in git_info:
                        todo_disable.append(k)
                    else:
                        commit_hash = git_info[normalized_url]['hash']
                        todo_checkout.append((k, v[1], commit_hash))
                        processed_urls.append(normalized_url)

            for k, v in unified_manager.nightly_inactive_nodes.items():
                if 'comfyui-manager' in k:
                    continue

                if cnr_repo_map.get(k):
                    repo_url = cnr_repo_map.get(k)
                    normalized_url = git_utils.normalize_url(repo_url)

                    if normalized_url in git_info:
                        commit_hash = git_info[normalized_url]['hash']
                        todo_enable.append((k, commit_hash))
                        processed_urls.append(normalized_url)

            for x in todo_disable:
                if attempt(unified_manager.unified_disable, x, False).result:
                    disabled_repos.append(x)
                else:
                    failed.append(x)

            for x in todo_enable:
                res = attempt(unified_manager.unified_enable, x[0], 'nightly')

                is_switched = False
                if res and res.target:
                    is_switched = repo_switch_commit(res.target, x[1])

                if not res.result:
                    failed.append(x[0])
                elif is_switched is None:
                    failed.append(f"{x[0]}@{x[1]}")
                elif is_switched:
                    checkout_repos.append(f"{x[0]}@{x[1]}")
                else:
                    enabled_repos.append(x[0])

            for name, path, commit_hash in todo_checkout:
                is_switched = repo_switch_commit(path, commit_hash)

                if is_switched:
                    checkout_repos.append(f"{name}@{commit_hash}")
                elif is_switched is None:
                    failed.append(f"{name}@{commit_hash}")
                else:
                    skip_node_packs.append(name)

            for x in git_info.keys():
                if x in processed_urls:
                    continue

                cnr = unified_manager.get_cnr_by_repo(x)
                if cnr is not None:
                    pack_id = cnr['id']
                    if 'comfyui-manager' in pack_id.lower():
                        skip_node_packs.append(pack_id)
                        processed_urls.append(x)
                        continue

                    # the url of the snapshot is what is cloned: the node list may not have the nodepack, or have another repository under its name
                    try:
                        res = unified_manager._install_git(pack_id, 'nightly', git_info[x]['clone_url'], no_deps=False, return_postinstall=True)
                    except Exception as e:
                        res = ManagedResult('fail').fail(f"[ComfyUI-Manager] {e}")
                    if res.result:
                        finish_clone(res, pack_id, unified_manager.active_nodes[pack_id][1], git_info[x]['hash'])
                    else:
                        failed.append(pack_id)
                        logging.error(res.msg)
                    processed_urls.append(x)

            for x in processed_urls:
                if x in git_info:
                    del git_info[x]

    # for unknown restore
    todo_disable = []
    todo_enable = []
    todo_checkout = []
    processed_urls = []

    for k2, v2 in unified_manager.unknown_active_nodes.items():
        if 'comfyui-manager' in k2.lower():
            continue

        repo_url = resolve_giturl_from_path(v2[1])

        if repo_url is None:
            continue

        normalized_url = git_utils.normalize_url(repo_url)

        if normalized_url not in git_info:
            todo_disable.append(k2)
        else:
            commit_hash = git_info[normalized_url]['hash']
            todo_checkout.append((k2, v2[1], commit_hash))
            processed_urls.append(normalized_url)

    for k2, v2 in unified_manager.unknown_inactive_nodes.items():
        repo_url = resolve_giturl_from_path(v2[1])

        if repo_url is None:
            continue

        normalized_url = git_utils.normalize_url(repo_url)

        if normalized_url in git_info:
            commit_hash = git_info[normalized_url]['hash']
            todo_enable.append((k2, commit_hash))
            processed_urls.append(normalized_url)

    for x in todo_disable:
        if attempt(unified_manager.unified_disable, x, True).result:
            disabled_repos.append(x)
        else:
            failed.append(x)

    for x in todo_enable:
        res = attempt(unified_manager.unified_enable, x[0], 'unknown')

        is_switched = False
        if res and res.target:
            is_switched = repo_switch_commit(res.target, x[1])

        if not res.result:
            failed.append(x[0])
        elif is_switched is None:
            failed.append(f"{x[0]}@{x[1]}")
        elif is_switched:
            checkout_repos.append(f"{x[0]}@{x[1]}")
        else:
            enabled_repos.append(x[0])

    for name, path, commit_hash in todo_checkout:
        is_switched = repo_switch_commit(path, commit_hash)

        if is_switched:
            checkout_repos.append(f"{name}@{commit_hash}")
        elif is_switched is None:
            failed.append(f"{name}@{commit_hash}")
        else:
            skip_node_packs.append(name)

    for x in processed_urls:
        if x in git_info:
            del git_info[x]

    for repo_url in git_info.keys():
        repo_name = unknown_node_id(repo_url)
        to_path = os.path.join(get_default_custom_nodes_path(), repo_name)
        res = unified_manager.repo_install(git_info[repo_url]['clone_url'], to_path, no_deps=False, return_postinstall=True)
        if not res.result:
            failed.append(repo_name)
            logging.error(res.msg)
            continue

        finish_clone(res, repo_name, to_path, git_info[repo_url]['hash'])

    pips_not_installed = manager_util.restore_pip_snapshot(pips, git_helper_extras)

    # print summary
    for x in cloned_repos:
        print(f"[ INSTALLED ] {x}")
    for x in installed_node_packs:
        print(f"[ INSTALLED ] {x}")
    for x in checkout_repos:
        print(f"[  CHECKOUT ] {x}")
    for x in switched_node_packs:
        print(f"[  SWITCHED ] {x}")
    for x in enabled_repos:
        print(f"[  ENABLED  ] {x}")
    for x in disabled_repos:
        print(f"[  DISABLED ] {x}")
    for x in skip_node_packs:
        print(f"[  SKIPPED  ] {x}")
    for x in dict.fromkeys(failed):
        print(f"[  FAILED   ] {x}")

    return not failed and not pips_not_installed


def parse_semver(tag_name):
    match = re.fullmatch(r'v(\d+)\.(\d+)\.(\d+)', tag_name)
    return tuple(int(x) for x in match.groups()) if match else None


def get_comfyui_versions(repo):
    remote_name = get_remote_name(repo)

    def normalize_describe(tag_name):
        if not tag_name:
            return None
        base = tag_name.split('-', 1)[0]
        return base if parse_semver(base) else None

    # Collect semver tags and sort descending (highest first)
    semver_tags = []
    for tag in repo.tags:
        semver = parse_semver(tag.name)
        if semver:
            semver_tags.append((semver, tag.name))
    semver_tags.sort(key=lambda x: x[0], reverse=True)
    semver_tags = [name for _, name in semver_tags]

    latest_tag = semver_tags[0] if semver_tags else None

    try:
        described = repo.git.describe('--tags')
    except Exception:
        described = ''

    try:
        exact_tag = repo.git.describe('--tags', '--exact-match')
    except Exception:
        exact_tag = ''

    head_is_default = False
    if remote_name:
        try:
            default_head_ref = repo.refs[f'{remote_name}/HEAD']
            default_commit = default_head_ref.reference.commit
            head_is_default = repo.head.commit == default_commit
        except Exception:
            head_is_default = False

    nearest_semver = normalize_describe(described)
    exact_semver = exact_tag if parse_semver(exact_tag) else None

    if head_is_default and not exact_tag:
        current_tag = 'nightly'
    else:
        current_tag = exact_tag or described or 'nightly'

    # Prepare semver list for display: top 4 plus the current/nearest semver if missing
    display_semver_tags = semver_tags[:4]
    if exact_semver and exact_semver not in display_semver_tags:
        display_semver_tags.append(exact_semver)
    elif nearest_semver and nearest_semver not in display_semver_tags:
        display_semver_tags.append(nearest_semver)

    versions = ['nightly']

    if current_tag and not exact_semver and current_tag not in versions and current_tag not in display_semver_tags:
        versions.append(current_tag)

    for tag in display_semver_tags:
        if tag not in versions:
            versions.append(tag)

    versions = versions[:6]

    return versions, current_tag, latest_tag


def is_comfyui_downgrade(tag):
    if tag == 'nightly':
        return False

    try:
        described = git.Repo(comfy_path).git.describe('--tags')
    except git.GitCommandError:
        return True

    release, _, commits_after_release = described.partition('-')
    current = parse_semver(release)
    target = parse_semver(tag)
    if current is None or target is None:
        return True

    return target <= current if commits_after_release else target < current


def comfyui_requirements_to_install(repo_path):
    requirements_path = os.path.join(repo_path, "requirements.txt")
    if not os.path.exists(requirements_path):
        return []

    installed = manager_util.get_installed_packages(renew=True)
    requirements = [manager_util.pip_install_args(line, cm_global.pip_overrides) for line in manager_util.read_requirements_lines(requirements_path)]
    return [x for x in requirements if x and not manager_util.is_known_to_be_met(x, installed)]


def install_comfyui_requirements(repo_path, requirements):
    if not requirements:
        return []

    print("Install: pip packages")
    failed = []
    pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, manager_files_path if manager_migration.has_system_user_api() else None)
    for install_args in requirements:
        try:
            installed = try_install_script("ComfyUI", repo_path, manager_util.make_pip_cmd(["install", *install_args]))
        except subprocess.CalledProcessError:
            installed = False
        if not installed:
            failed.append(' '.join(install_args))
    pip_fixer.fix_broken()
    return failed


def check_update_comfyui(stable):
    import folder_paths
    if not hasattr(folder_paths, 'get_user_directory'):
        return ManagedResult('update-comfyui').fail("The Manager cannot update this ComfyUI. Update ComfyUI with git.")

    if not os.path.exists(os.path.join(comfy_path, '.git')):
        return ManagedResult('update-comfyui').fail(f"ComfyUI is not a git repository: {comfy_path}")

    if comfyui_remote_name(git.Repo(comfy_path)) is None:
        return ManagedResult('update-comfyui').fail("ComfyUI has no remote to update from")

    return Plan('update-comfyui', {'stable': stable})


def update_comfyui(stable):
    plan = check_update_comfyui(stable)
    if not isinstance(plan, Plan):
        return plan

    try:
        if stable:
            res, version = update_to_stable_comfyui(comfy_path)
        else:
            res, version = update_path(comfy_path), 'nightly'
    except (ValueError, git.GitCommandError) as e:
        reason = failure_reason(e)
        return ManagedResult('update-comfyui').fail(f"Updating ComfyUI has failed: {reason}", reason)

    requirements = comfyui_requirements_to_install(comfy_path)
    if res != 'updated' and not requirements:
        return ManagedResult('skip').with_msg("ComfyUI is already up to date.")

    failed = install_comfyui_requirements(comfy_path, requirements)
    if failed:
        done = f"ComfyUI is updated to {version}" if res == 'updated' else "ComfyUI is already up to date"
        return ManagedResult('update-comfyui').fail(f"{done}, but some of its requirements could not be installed: {', '.join(failed)}")

    return ManagedResult('update-comfyui').with_msg(version)


def check_switch_comfyui(version):
    import folder_paths
    if not hasattr(folder_paths, 'get_user_directory'):
        return ManagedResult('switch-comfyui').fail("The Manager cannot switch the version of this ComfyUI. Update ComfyUI with git.")

    if not os.path.exists(os.path.join(comfy_path, '.git')):
        return ManagedResult('switch-comfyui').fail(f"ComfyUI is not a git repository: {comfy_path}")

    repo = git.Repo(comfy_path)
    if version == 'nightly':
        if not repo.remotes:
            return ManagedResult('switch-comfyui').fail("ComfyUI has no remote to switch from")
    else:
        tag = next((x for x in repo.tags if x.name == version), None)
        if tag is None:
            return ManagedResult('switch-comfyui').fail(f"Unknown ComfyUI version: {version}")
        if repo.head.commit == tag.commit and get_config()['update_policy'] == 'stable-comfyui':
            return ManagedResult('skip').with_msg(f"ComfyUI is already at {version}")

    return Plan('switch-comfyui', {'version': version, 'from': repo.head.commit.hexsha})


def switch_comfyui(version, scheduled_from):
    plan = check_switch_comfyui(version)
    if not isinstance(plan, Plan):
        return plan

    if plan.params['from'] != scheduled_from and is_comfyui_downgrade(version):
        return ManagedResult('switch-comfyui').fail(f"ComfyUI moved since the switch to {version} was scheduled, and the switch would now move it to an older version. Schedule it again.")

    repo = git.Repo(comfy_path)
    if version == 'nightly':
        remote = repo.remote(name=comfyui_remote_name(repo))
        remote.fetch()
        if not switch_to_default_branch(repo, remote.name):
            return ManagedResult('switch-comfyui').fail("Failed to switch ComfyUI to its default branch")
        remote.pull()
        print("[ComfyUI-Manager] ComfyUI version is switched to the latest 'master' version")
    else:
        repo.git.checkout(version)
        print(f"[ComfyUI-Manager] ComfyUI version is switched to '{version}'")

    failed = install_comfyui_requirements(comfy_path, comfyui_requirements_to_install(comfy_path))

    config = configparser.ConfigParser(strict=False, interpolation=None)
    if not config.read(manager_config_path) and os.path.exists(manager_config_path):
        raise OSError(f"'{manager_config_path}' exists but could not be read, so the update policy is not written")
    if not config.has_section('default'):
        config['default'] = {}
    config['default']['update_policy'] = 'nightly-comfyui' if version == 'nightly' else 'stable-comfyui'
    with open(manager_config_path, 'w') as configfile:
        config.write(configfile)

    if failed:
        return ManagedResult('switch-comfyui').fail(f"ComfyUI is switched to {version}, but some of its requirements could not be installed: {', '.join(failed)}")
    return ManagedResult('switch-comfyui').with_msg(version)


def resolve_giturl_from_path(fullpath):
    """
    resolve giturl path of unclassified custom node based on remote url in .git/config
    """
    git_config_path = os.path.join(fullpath, '.git', 'config')

    if not os.path.exists(git_config_path):
        return "unknown"

    config = git_utils.read_git_config(git_config_path)
    if config is None:
        return None

    for k, v in config.items():
        if k.startswith('remote ') and v.get('url'):
            return v['url']

    return None


def redo_submodule_update(repo, repo_path):
    if os.path.exists(os.path.join(repo_path, '.gitmodules')):
        repo.git.submodule('update', '--recursive')


def repo_switch_commit(repo_path, commit_hash):
    if commit_hash == 'unknown':
        return False

    try:
        repo = git.Repo(repo_path)
        if repo.head.commit.hexsha != commit_hash:
            repo.git.checkout(commit_hash)
            repo.git.submodule('update', '--init', '--recursive')
            return True

        redo_submodule_update(repo, repo_path)
        return False
    except Exception as e:
        logging.error(f"[ComfyUI-Manager] Failed to check out '{repo_path}' at {commit_hash}: {e}")
        return None
