"""
description:
    `manager_core` contains the core implementation of the management functions in ComfyUI-Manager.
"""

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

from ..common.git_compat import open_repo, clone_repo, clone_last_commit, environment_with_credentials, GitCommandError
try:
    from git.remote import RemoteProgress
except ImportError:
    RemoteProgress = object
from comfyui_manager.common.timestamp_utils import get_timestamp_for_path, get_backup_branch_name
from urllib.parse import urlparse
from tqdm.auto import tqdm
import time
import yaml
import zipfile
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed

orig_print = print

import rich
from rich.console import Console
from rich.markup import escape
from packaging import version

import uuid

from ..common import cm_global
from ..common.config_writer import DirtyTrackingConfig, with_valid_values, without_token, write_config_merged
from ..common import cnr_utils
from ..common import manager_util
from ..common import manager_security
from ..common import git_utils
from ..common.git_utils import failure_reason
from ..common import workflow_deps
from ..common import manager_downloader
from ..common.node_package import InstalledNodePackage, InvalidInstallation, is_link
from ..common.enums import NetworkMode, SecurityLevel, DBMode
from ..common import context


def print(*objects, sep=" ", end="\n", file=None, style=None):
    console = rich.get_console() if file is None else Console(file=file)
    console.print(*objects, sep=sep, end=end, style=style, highlight=style is None, markup=False, emoji=False, soft_wrap=True)


try:
    from importlib.metadata import version as _pkg_version
    _raw_version = _pkg_version("comfyui-manager")
except Exception:
    _raw_version = "unknown"

version_str = f"V{_raw_version}"


DEFAULT_CHANNEL = "https://raw.githubusercontent.com/Comfy-Org/ComfyUI-Manager/main"
DEFAULT_CHANNEL_URLS = {"https://raw.githubusercontent.com/Comfy-Org/ComfyUI-Manager/main", "https://raw.githubusercontent.com/ltdrdata/ComfyUI-Manager/main"}

# SSH git URL pattern (e.g., git@github.com:user/repo.git)
SSH_URL_PATTERN = re.compile(r"^(.+@|ssh://).+:.+$")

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
        except Exception:
            default_custom_nodes_path = os.path.abspath(os.path.join(manager_util.comfyui_manager_path, '..'))

    return default_custom_nodes_path


def get_custom_nodes_paths():
        try:
            import folder_paths
            return folder_paths.get_folder_paths("custom_nodes")
        except Exception:
            custom_nodes_path = os.path.abspath(os.path.join(manager_util.comfyui_manager_path, '..'))
            return [custom_nodes_path]


def get_script_env():
    new_env = os.environ.copy()
    git_exe = get_config().get('git_exe')
    if git_exe is not None:
        new_env['GIT_EXE_PATH'] = git_exe

    if 'COMFYUI_PATH' not in new_env:
        new_env['COMFYUI_PATH'] = context.comfy_path

    if 'COMFYUI_FOLDERS_BASE_PATH' not in new_env:
        new_env['COMFYUI_FOLDERS_BASE_PATH'] = context.comfy_path

    if 'CM_USE_PYGIT2' in os.environ:
        new_env['CM_USE_PYGIT2'] = os.environ['CM_USE_PYGIT2']

    return new_env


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


cached_config = None
js_path = None

channel_dict = None
valid_channels = {'default', 'local', DEFAULT_CHANNEL}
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
        self.not_checked = []
        self.target = None
        self.postinstall = lambda: True
        self.ver = None

    def append(self, item):
        self.items.append(item)

    def fail(self, msg):
        self.result = False
        self.msg = msg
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


class NormalizedKeyDict:
    def __init__(self):
        self._store = {}
        self._key_map = {}

    def _normalize_key(self, key):
        if isinstance(key, str):
            return key.strip().lower()
        return key

    def canonical_key(self, key):
        return self._key_map.get(self._normalize_key(key), key)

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
        # 1. Direct cnr_id lookup
        info = self.active_nodes.get(x)
        if info is not None:
            return os.path.basename(info[1])

        # 2. URL/aux_id → cnr_id conversion via repo_cnr_map
        cnr_info = self.get_cnr_by_repo(x)
        if cnr_info is not None:
            cnr_id = cnr_info['id']
            info = self.active_nodes.get(cnr_id)
            if info is not None:
                return os.path.basename(info[1])

        # 3. Fallback: search unknown_active_nodes by URL
        normalized_x = git_utils.normalize_url(x)
        for url, fullpath in self.unknown_active_nodes.values():
            if url is not None and git_utils.normalize_url(url) == normalized_x:
                return os.path.basename(fullpath)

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

            if version_spec not in ('unknown', 'nightly'):
                node_name = self.cnr_map.canonical_key(node_name)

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
                    return {'id': info['id'], 'ver': info['version']}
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

    def fetch_or_pull_git_repo(self, is_pull=False):
        updated = set()
        failed = set()

        def check_update(node_name, fullpath, ver_spec):
            try:
                if is_pull:
                    is_updated, success = git_repo_update_check_with(fullpath, do_update=True)
                else:
                    is_updated, success = git_repo_update_check_with(fullpath, do_fetch=True)

                return f"{node_name}@{ver_spec}", is_updated, success
            except Exception:
                traceback.print_exc()

            return f"{node_name}@{ver_spec}", False, False

        with ThreadPoolExecutor() as executor:
            futures = []

            for k, v in self.unknown_active_nodes.items():
                if v[1] not in self.invalid_installations:
                    futures.append(executor.submit(check_update, k, v[1], 'unknown'))

            for k, v in self.active_nodes.items():
                if v[0] == 'nightly':
                    futures.append(executor.submit(check_update, k, v[1], 'nightly'))

            for future in as_completed(futures):
                item, is_updated, success = future.result()

                if is_updated:
                    updated.add(item)

                if not success:
                    failed.add(item)

        return dict(updated=list(updated), failed=list(failed))

    def is_enabled(self, node_id, version_spec=None):
        """
        1. true if node_id@<specified_version> is enabled
        2. true if node_id@<any> is enabled and version_spec==None
        3. false otherwise

        remark: latest version_spec is not allowed. Must be resolved before call.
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

        remark: latest version_spec is not allowed. Must be resolved before call.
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
        import folder_paths

        self.custom_node_map_cache = {}
        self.cnr_inactive_nodes = NormalizedKeyDict()      # node_id -> node_version -> fullpath
        self.nightly_inactive_nodes = NormalizedKeyDict()  # node_id -> fullpath
        self.unknown_inactive_nodes = {}  # node_id -> repo url * fullpath
        self.unknown_active_nodes = {}    # node_id -> repo url * fullpath
        self.active_nodes = NormalizedKeyDict()            # node_id -> node_version * fullpath
        self.invalid_installations = {}

        if get_config()['network_mode'] != 'public' or manager_util.is_manager_pip_package():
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
            except Exception:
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
        except Exception:
            return version.parse("0.0.0")

    def execute_install_script(self, url, repo_path, instant_execution=False, lazy_mode=False, no_deps=False, fixed=None):
        install_script_path = os.path.join(repo_path, "install.py")
        requirements_path = os.path.join(repo_path, "requirements.txt")

        res = True
        if lazy_mode:
            install_cmd = ["#LAZY-INSTALL-SCRIPT", sys.executable]
            return try_install_script(url, repo_path, install_cmd)
        else:
            if not no_deps and manager_util.use_unified_resolver:
                # Unified mode: skip per-node pip install (deps resolved at startup batch)
                logging.info("[UnifiedDepResolver] deps deferred to startup batch resolution for %s", repo_path)
            elif os.path.exists(requirements_path) and not no_deps:
                print("Install: pip packages")
                pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), context.comfy_path, context.manager_files_path)
                lines = manager_util.robust_readlines(requirements_path)
                # a fix is held back by what the same fix has done, and not by an install or another fix of the session
                done = self.processed_install if fixed is None else fixed
                for line in lines:
                    install_args = manager_util.pip_install_args(line, cm_global.pip_overrides)
                    package_name = name_in_a_session(install_args, repo_path, repo_path)
                    if install_args and package_name not in done:
                        install_cmd = manager_util.make_pip_cmd(["install", *install_args]) if fixed is None else manager_util.fix_cmd(install_args)
                        res = res and try_install_script(url, repo_path, install_cmd, instant_execution=instant_execution)
                        if res:
                            self.processed_install.add(package_name)
                            done.add(package_name)

                pip_fixer.fix_broken()

            if os.path.exists(install_script_path) and install_script_path not in self.processed_install:
                print("Install: install script")
                install_cmd = [sys.executable, "install.py"]
                res = res and try_install_script(url, repo_path, install_cmd, instant_execution=instant_execution)
                if res:
                    self.processed_install.add(install_script_path)

        return res

    def reserve_cnr_switch(self, target, zip_url, from_path, to_path, no_deps, status=''):
        script_path = os.path.join(context.manager_startup_script_path, "install-scripts.txt")
        with open(script_path, "a", encoding="utf-8") as file:
            obj = [target, "#LAZY-CNR-SWITCH-SCRIPT", zip_url, from_path, to_path, no_deps, get_default_custom_nodes_path(), sys.executable, status]
            file.write(f"{obj}\n")

        print(f"Installation reserved: {target}")

        return True

    def unified_fix(self, node_id, version_spec, instant_execution=False, no_deps=False, fixed=None):
        """
        fix dependencies

        `fixed`: the requirement lines that this fix has done, for a fix of several packs to share
        """

        result = ManagedResult('fix')

        if version_spec == 'unknown':
            info = self.unknown_active_nodes.get(node_id)
        else:
            info = self.active_nodes.get(node_id)

        if info is None or not os.path.exists(info[1]):
            return result.fail(f'not found: {node_id}@{version_spec}')

        res = self.execute_install_script(node_id, info[1], instant_execution=instant_execution, no_deps=no_deps, fixed=set() if fixed is None else fixed)
        if not res:
            return result.fail(f"Failed to execute install script: {node_id}@{version_spec}")

        return result

    def _get_cnr_install_info(self, node_id, version_spec):
        node_info = cnr_utils.install_node(node_id, version_spec)
        if (node_info is not None and node_info.status == 'NodeVersionStatusFlagged'
                and not manager_funcs.is_flagged_install_allowed(node_id)):
            logging.error(manager_security.FLAGGED_NODEPACK_INSTALL_GUIDANCE)
            raise manager_security.FlaggedInstallNotAllowed(manager_security.FLAGGED_NODEPACK_INSTALL_ERROR)
        return node_info

    def cnr_switch_version(self, node_id, version_spec=None, instant_execution=False, no_deps=False, return_postinstall=False):
        result = ManagedResult('switch-cnr')

        try:
            node_info = self._get_cnr_install_info(node_id, version_spec)
        except PermissionError as exc:
            return result.fail(str(exc))
        if node_info is None or not node_info.download_url:
            return result.fail(f'not available node: {node_id}@{version_spec}')

        return self._cnr_switch_version(node_id, node_info, instant_execution, no_deps, return_postinstall)

    def _cnr_switch_version(self, node_id, node_info, instant_execution=False, no_deps=False, return_postinstall=False):
        """Execute a switch using the checked CNR response."""
        if self.active_nodes[node_id][0] == node_info.version:
            return ManagedResult('skip').with_msg("Up to date")

        if instant_execution:
            return self._cnr_switch_version_instant(node_id, node_info, no_deps, return_postinstall)
        return self._cnr_switch_version_lazy(node_id, node_info, no_deps, return_postinstall)

    def _cnr_switch_version_lazy(self, node_id, node_info, no_deps=False, return_postinstall=False):
        """Reserve a switch using the validated install response."""
        result = ManagedResult('switch-cnr')
        version_spec = node_info.version
        zip_url = node_info.download_url
        from_path = self.active_nodes[node_id][1]
        target = node_id
        to_path = os.path.join(get_default_custom_nodes_path(), target)

        def postinstall():
            return self.reserve_cnr_switch(target, zip_url, from_path, to_path, no_deps, node_info.status)

        if return_postinstall:
            return result.with_postinstall(postinstall)
        else:
            if not postinstall():
                return result.fail(f"Failed to execute install script: {node_id}@{version_spec}")

        return result

    def _cnr_switch_version_instant(self, node_id, node_info, no_deps=False, return_postinstall=False):
        """Apply a switch using the validated install response."""
        result = ManagedResult('switch-cnr')
        version_spec = node_info.version

        # 1. download
        archive_name = f"CNR_temp_{str(uuid.uuid4())}.zip"  # should be unpredictable name - security precaution
        download_path = os.path.join(get_default_custom_nodes_path(), archive_name)
        manager_downloader.basic_download_url(node_info.download_url, get_default_custom_nodes_path(), archive_name)

        install_path = self.active_nodes[node_id][1]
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
            res = self.execute_install_script(f"{node_id}@{version_spec}", install_path, instant_execution=True, no_deps=no_deps)
            return res

        if return_postinstall:
            return result.with_postinstall(postinstall)
        else:
            if not postinstall():
                return result.fail(f"Failed to execute install script: {node_id}@{version_spec}")

        return result

    def disable_for_replacement(self, node_id, to_path):
        """
        Disable the enabled version of node_id, for another version that goes to to_path.
        Fails with nothing changed when anything but the folder of the enabled version is at to_path.
        """
        result = ManagedResult('disable')
        enabled = self.active_nodes.get(node_id)
        on_disk = enabled is not None and os.path.exists(enabled[1])
        if os.path.lexists(to_path) and not (on_disk and os.path.samestat(os.lstat(enabled[1]), os.lstat(to_path))):
            return result.fail(f'Destination already exists: {to_path}')

        if on_disk:
            return self.unified_disable(node_id, False)

        return result

    def unified_enable(self, node_id: str, version_spec=None):
        """
        priority if version_spec == None
        1. CNR latest in disk
        2. nightly
        3. unknown

        remark: latest version_spec is not allowed. Must be resolved before call.
        """

        result = ManagedResult('enable')
        if 'comfyui-manager' in node_id.lower():
            return result.fail(f"ignored: enabling '{node_id}'")

        if version_spec is None:
            version_spec = self.resolve_unspecified_version(node_id, guess_mode='inactive')
            if version_spec is None and not self.is_enabled(node_id):
                return result.fail(f'Specified inactive node not exists: {node_id}')

        if self.is_enabled(node_id, version_spec):
            return ManagedResult('skip').with_msg('Already enabled')

        if not self.is_disabled(node_id, version_spec):
            return ManagedResult('skip').with_msg('Not installed')

        from_path = None
        to_path = None

        if version_spec == 'unknown':
            repo_and_path = self.unknown_inactive_nodes.get(node_id)
            if repo_and_path is None:
                return result.fail(f'Specified inactive node not exists: {node_id}@unknown')
            from_path = repo_and_path[1]

            base_path = extract_base_custom_nodes_dir(from_path)
            to_path = os.path.join(base_path, node_id)
        elif version_spec == 'nightly':
            from_path = self.nightly_inactive_nodes.get(node_id)
            if from_path is None:
                return result.fail(f'Specified inactive node not exists: {node_id}@nightly')
            base_path = extract_base_custom_nodes_dir(from_path)
            to_path = os.path.join(base_path, node_id)
        elif version_spec is not None:
            cnr_info = self.cnr_inactive_nodes.get(node_id)

            if cnr_info is None or len(cnr_info) == 0:
                return result.fail(f'Specified inactive cnr node not exists: {node_id}')

            if version_spec == "cnr":
                version_spec = next(iter(cnr_info))

            if version_spec not in cnr_info:
                return result.fail(f'Specified inactive node not exists: {node_id}@{version_spec}')

            from_path = cnr_info[version_spec]
            base_path = extract_base_custom_nodes_dir(from_path)
            to_path = os.path.join(base_path, node_id)

        if from_path is None or not os.path.exists(from_path):
            return result.fail(f'Specified inactive node path not exists: {from_path}')

        if version_spec == 'unknown':
            if os.path.lexists(to_path):
                return result.fail(f'Destination already exists: {to_path}')
        else:
            res = self.disable_for_replacement(node_id, to_path)
            if not res.result:
                return res

        # move from disk
        shutil.move(from_path, to_path)

        # update cache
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

    def unified_disable(self, node_id: str, is_unknown):
        result = ManagedResult('disable')

        if 'comfyui-manager' in node_id.lower():
            return result.fail(f"ignored: disabling '{node_id}'")

        if is_unknown:
            version_spec = 'unknown'
        else:
            version_spec = None

        if not self.is_enabled(node_id, version_spec):
            if not self.is_disabled(node_id, version_spec):
                return ManagedResult('skip').with_msg('Not installed')
            else:
                return ManagedResult('skip').with_msg('Already disabled')

        if is_unknown:
            repo_and_path = self.unknown_active_nodes.get(node_id)

            if repo_and_path is None or not os.path.exists(repo_and_path[1]):
                return result.fail(f'Specified active node not exists: {node_id}')

            base_path = extract_base_custom_nodes_dir(repo_and_path[1])
            to_path = os.path.join(base_path, '.disabled', node_id)
            if os.path.lexists(to_path):
                return result.fail(f'Destination already exists: {to_path}')

            # shutil.move copies the folder when .disabled is missing
            os.makedirs(os.path.dirname(to_path), exist_ok=True)
            shutil.move(repo_and_path[1], to_path)
            result.append((repo_and_path[1], to_path))

            self.unknown_inactive_nodes[node_id] = repo_and_path[0], to_path
            del self.unknown_active_nodes[node_id]
            self.move_invalid_installation(repo_and_path[1], to_path, False)

            return result

        ver_and_path = self.active_nodes.get(node_id)

        if ver_and_path is None or not os.path.exists(ver_and_path[1]):
            return result.fail(f'Specified active node not exists: {node_id}')

        base_path = extract_base_custom_nodes_dir(ver_and_path[1])

        # NOTE: A disabled node may have multiple versions, so preserve it using the `@ suffix`.
        to_path = os.path.join(base_path, '.disabled', f"{node_id}@{ver_and_path[0].replace('.', '_')}")
        if os.path.lexists(to_path):
            return result.fail(f'Destination already exists: {to_path}')

        os.makedirs(os.path.dirname(to_path), exist_ok=True)
        shutil.move(ver_and_path[1], to_path)
        result.append((ver_and_path[1], to_path))

        if ver_and_path[0] == 'nightly':
            self.nightly_inactive_nodes[node_id] = to_path
        else:
            self.add_to_cnr_inactive_nodes(node_id, ver_and_path[0], to_path)

        del self.active_nodes[node_id]

        return result

    def unified_uninstall(self, node_id: str, is_unknown: bool):
        """
        Remove whole installed custom nodes including inactive nodes
        """
        result = ManagedResult('uninstall')

        if 'comfyui-manager' in node_id.lower():
            return result.fail(f"ignored: uninstalling '{node_id}'")

        if is_unknown:
            # remove from actives
            repo_and_path = self.unknown_active_nodes.get(node_id)

            is_removed = False

            if repo_and_path is not None and os.path.exists(repo_and_path[1]):
                rmtree(repo_and_path[1])
                result.append(repo_and_path[1])
                del self.unknown_active_nodes[node_id]
                self.invalid_installations.pop(repo_and_path[1], None)

                is_removed = True

            # remove from inactives
            repo_and_path = self.unknown_inactive_nodes.get(node_id)

            if repo_and_path is not None and os.path.exists(repo_and_path[1]):
                rmtree(repo_and_path[1])
                result.append(repo_and_path[1])
                del self.unknown_inactive_nodes[node_id]
                self.invalid_installations.pop(repo_and_path[1], None)

                is_removed = True

            if is_removed:
                return result
            else:
                return ManagedResult('skip')

        # remove from actives
        ver_and_path = self.active_nodes.get(node_id)

        if ver_and_path is not None and os.path.exists(ver_and_path[1]):
            try_rmtree(node_id, ver_and_path[1])
            result.items.append(ver_and_path)
            del self.active_nodes[node_id]

        # remove from nightly inactives
        fullpath = self.nightly_inactive_nodes.get(node_id)
        if fullpath is not None and os.path.exists(fullpath):
            try_rmtree(node_id, fullpath)
            result.items.append(('nightly', fullpath))
            del self.nightly_inactive_nodes[node_id]

        # remove from cnr inactives
        ver_map = self.cnr_inactive_nodes.get(node_id)
        if ver_map is not None:
            for key, fullpath in ver_map.items():
                try_rmtree(node_id, fullpath)
                result.items.append((key, fullpath))
            del self.cnr_inactive_nodes[node_id]

        if len(result.items) == 0 and self.has_no_valid_installation(node_id):
            for installation in self.invalid_installations_of(node_id):
                if os.path.exists(installation.fullpath):
                    rmtree(installation.fullpath)
                    result.append(('unknown', installation.fullpath))
                self.forget_folders([installation.fullpath])

        if len(result.items) == 0:
            return ManagedResult('skip').with_msg('Not installed')

        return result

    def cnr_install(self, node_id: str, version_spec=None, instant_execution=False, no_deps=False, return_postinstall=False):
        result = ManagedResult('install-cnr')

        if 'comfyui-manager' in node_id.lower():
            return result.fail(f"ignored: installing '{node_id}'")

        try:
            node_info = self._get_cnr_install_info(node_id, version_spec)
        except PermissionError as exc:
            return result.fail(str(exc))
        if node_info is None or not node_info.download_url:
            return result.fail(f'not available node: {node_id}@{version_spec}')

        result = self._cnr_install(node_id, node_info, instant_execution, no_deps, return_postinstall)
        # Keep the requested version in the public result.
        if result.target is not None:
            result.target = version_spec
        return result

    def _cnr_install(self, node_id, node_info, instant_execution=False, no_deps=False, return_postinstall=False, clean_up=None):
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

        try:
            manager_downloader.download_url(node_info.download_url, get_default_custom_nodes_path(), archive_name)
        except Exception:
            manager_downloader.remove_failed_download(get_default_custom_nodes_path(), archive_name)
            raise
        os.makedirs(install_path, exist_ok=True)
        try:
            extracted = manager_util.extract_package_as_zip(download_path, install_path)
        except Exception as e:
            # Left in place, the new directory makes the next install fail with 'Install path already exists'.
            # A cleanup that fails as well is logged: the extraction error is the one to report.
            try:
                clean_up(node_id, install_path)
            except Exception as cleanup_error:
                logging.warning(f"[ComfyUI-Manager] Failed to clean up '{install_path}': {cleanup_error}")
            return result.fail(f'Failed to extract archive: {node_id}@{version_spec}: {e}')
        finally:
            try:
                os.remove(download_path)
            except OSError:
                pass
        result.to_path = install_path

        if extracted is None:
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
            return self.execute_install_script(node_id, install_path, instant_execution=instant_execution, no_deps=no_deps)

        if return_postinstall:
            return result.with_postinstall(postinstall)
        else:
            if not postinstall():
                return result.fail(f"Failed to execute install script: {node_id}@{version_spec}")

        return result

    def repo_install(self, url: str, repo_path: str, instant_execution=False, no_deps=False, return_postinstall=False, whole_history=False):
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

            depth = 0 if whole_history else get_config()['git_clone_depth']
            if not instant_execution and platform.system() == 'Windows':
                res = manager_funcs.run_script([sys.executable, context.git_script_path, "--clone", get_default_custom_nodes_path(), clone_url, repo_path] + (['--depth', str(depth)] if depth else []), cwd=get_default_custom_nodes_path())
                if res != 0:
                    return result.fail(f"Failed to clone repo: {git_utils.url_without_credentials(clone_url)}")
            else:
                clone_progress = GitProgress()
                repo = clone_repo(clone_url, repo_path, progress=clone_progress, depth=depth)
                repo.clear_cache()
                repo.close()

            # an install script that ran in this folder was of the pack that was there before the clone
            self.processed_install.discard(os.path.join(repo_path, 'install.py'))

            def postinstall():
                return self.execute_install_script(git_utils.url_without_credentials(url), repo_path, instant_execution=instant_execution, no_deps=no_deps)

            if return_postinstall:
                return result.with_postinstall(postinstall)
            else:
                if not postinstall():
                    return result.fail(f"Failed to execute install script: {git_utils.url_without_credentials(url)}")

        except Exception as e:
            traceback.print_exc()
            return result.fail(f"Install(git-clone) error[2]: {git_utils.url_without_credentials(url)} / {failure_reason(e, clone_progress)}")

        print("Installation was successful.")
        return result

    def repo_update(self, repo_path, instant_execution=False, no_deps=False, return_postinstall=False):
        result = ManagedResult('update-git')

        if not os.path.exists(os.path.join(repo_path, '.git')):
            return result.fail(f'Not a git repository: {repo_path}')

        # version check
        with open_repo(repo_path) as repo:
            if repo.head_is_detached:
                if not switch_to_default_branch(repo):
                    return result.fail(f"Failed to switch to default branch: {repo_path}")

            branch_name = repo.active_branch_name

            try:
                remote_name = repo.get_tracking_remote_name()
            except Exception:
                print(f"[ComfyUI-Manager] There is no tracking branch ({branch_name})")
                remote_name = get_remote_name(repo)

            if remote_name is None:
                return result.fail(f"Failed to get remote when installing: {repo_path}")

            remote = repo.get_remote(remote_name)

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

            commit_hash = repo.head_commit_hexsha
            if repo.has_ref(f'{remote_name}/{branch_name}'):
                remote_commit_hash = repo.get_ref_commit_hexsha(f'{remote_name}/{branch_name}')
            else:
                return result.fail(f"Not updatable branch: {branch_name}")

            if commit_hash != remote_commit_hash:
                git_pull(repo_path)

                if len(repo.list_remotes()) > 0:
                    url = repo.get_remote_url(0)
                else:
                    url = "unknown repo"

                def postinstall():
                    return self.execute_install_script(url, repo_path, instant_execution=instant_execution, no_deps=no_deps)

                if return_postinstall:
                    return result.with_postinstall(postinstall)
                else:
                    if not postinstall():
                        return result.fail(f"Failed to execute install script: {url}")

                return result
            else:
                return ManagedResult('skip').with_msg('Up to date')

    def unified_update(self, node_id, version_spec=None, instant_execution=False, no_deps=False, return_postinstall=False):
        orig_print(f"Updating: {node_id}")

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

        if version_spec is None:
            return ManagedResult('update').fail(f'Update not available: {node_id}@{version_spec}').with_ver(version_spec)

        if version_spec == 'nightly':
            return self.repo_update(self.active_nodes[node_id][1], instant_execution=instant_execution, no_deps=no_deps, return_postinstall=return_postinstall).with_target('nightly').with_ver('nightly')
        elif version_spec == 'unknown':
            return self.repo_update(self.unknown_active_nodes[node_id][1], instant_execution=instant_execution, no_deps=no_deps, return_postinstall=return_postinstall).with_target('unknown').with_ver('unknown')
        else:
            return self.cnr_switch_version(node_id, instant_execution=instant_execution, no_deps=no_deps, return_postinstall=return_postinstall).with_ver('cnr')

    def _git_install_path(self, node_id, version_spec, repo_url):
        to_path = os.path.abspath(os.path.join(get_default_custom_nodes_path(), node_id))

        if version_spec == 'nightly':
            # use `repo name` as a dir name instead of `cnr id` if system added nodepack (i.e. publisher is null)
            cnr = self.cnr_map.get(node_id)

            if cnr is not None and cnr.get('publisher') is None:
                repo_name = os.path.basename(git_utils.normalize_url(repo_url))
                to_path = os.path.abspath(os.path.join(get_default_custom_nodes_path(), repo_name))

        return to_path

    def _install_git(self, node_id, version_spec, repo_url, instant_execution=False, no_deps=False, return_postinstall=False, whole_history=False):
        to_path = self._git_install_path(node_id, version_spec, repo_url)

        replaced_version = None
        if version_spec == 'nightly':
            # disable cnr nodes
            if self.is_enabled(node_id, 'cnr'):
                replaced_version = self.get_cnr_active_version(node_id)
                res = self.disable_for_replacement(node_id, to_path)
                if not res.result:
                    return res

        res = self.repo_install(repo_url, to_path, instant_execution=instant_execution, no_deps=no_deps, return_postinstall=return_postinstall, whole_history=whole_history)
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

    async def install_by_id(self, node_id: str, version_spec=None, channel=None, mode=None, instant_execution=False, no_deps=False, return_postinstall=False, repo_url=None):
        """
        priority if version_spec == None
        1. CNR latest
        2. unknown

        remark: latest version_spec is not allowed. Must be resolved before call.
        """

        if 'comfyui-manager' in node_id.lower():
            return ManagedResult('skip').fail(f"ignored: installing '{node_id}'")

        if version_spec is None:
            if node_id in self.cnr_map:
                self.forget_gone_disabled_versions_if_one_is_left(node_id)
            if self.is_enabled(node_id):
                return ManagedResult('skip')
            elif self.is_disabled(node_id):
                return self.unified_enable(node_id)
            else:
                version_spec = self.resolve_unspecified_version(node_id)

        if repo_url is None and (version_spec == 'unknown' or version_spec == 'nightly'):
            try:
                repo_url = await self._get_git_install_url(node_id, version_spec, channel, mode)
            except InvalidChannel as exc:
                return ManagedResult('fail').fail(exc.reason)
            except LookupError as exc:
                return ManagedResult('install').fail(str(exc))

        if self.is_enabled(node_id, version_spec):
            return ManagedResult('skip').with_target(f"{node_id}@{version_spec}")

        elif self.is_disabled(node_id, version_spec):
            return self.unified_enable(node_id, version_spec)

        elif version_spec == 'unknown' or version_spec == 'nightly':
            return self._install_git(node_id, version_spec, repo_url, instant_execution, no_deps, return_postinstall)

        # Check before changing the existing pack, then reuse this response.
        try:
            node_info = self._get_cnr_install_info(node_id, version_spec)
        except PermissionError as exc:
            return ManagedResult('install-cnr').fail(str(exc))
        if node_info is None or not node_info.download_url:
            return ManagedResult('install-cnr').fail(f'not available node: {node_id}@{version_spec}')

        if self.is_disabled(node_id, version_spec):
            # enable and return if specified version is disabled
            return self.unified_enable(node_id, version_spec)

        if self.is_disabled(node_id, "cnr"):
            # enable and switch version if cnr is disabled (not specified version)
            res = self.unified_enable(node_id, "cnr")
            if not res.result:
                return res
            return self._cnr_switch_version(node_id, node_info, instant_execution, no_deps, return_postinstall)

        if self.is_enabled(node_id, "cnr"):
            return self._cnr_switch_version(node_id, node_info, instant_execution, no_deps, return_postinstall)

        if self.is_enabled(node_id, 'nightly'):
            # disable nightly nodes
            res = self.disable_for_replacement(node_id, os.path.join(get_default_custom_nodes_path(), node_id))
            if not res.result:
                return res

        res = self._cnr_install(node_id, node_info, instant_execution, no_deps, return_postinstall)
        if res.result:
            self.active_nodes[node_id] = version_spec, res.to_path

        return res

    async def dependency_changes(self, node_id, version_spec, channel=None, mode=None):
        """
        The installed pip packages that an install of the nodepack would move to another version, as the items of the result.

        The requirements are read from the files of that version, in a temporary folder, and the installer
        tells what each line would install, in one dry run for a line, as the install runs one line at a
        time. Only the lines that the install runs are asked. An install of a version that is in
        custom_nodes runs none. An install that puts its pip commands off to the next start of ComfyUI
        (on Windows, with `always_lazy_install`, and a switch from another registry version) leaves out
        the line of a package that is installed, unless the line asks for a newer version. An install
        leaves out a line that an install of this session has run, whether it runs its lines or puts them
        off; the start that carries out a switch reads the requirements itself and runs such a line.

        A line whose packages the installer does not tell without a build is not checked: it is in
        `not_checked` of the result, as {'requirement', 'reason'}, and the other lines are checked.
        manager_util.dry_run_install() says which lines those are.

        A line is checked against the packages installed now. The install runs it after the lines
        before it have changed the packages, and repairs some packages afterwards (`PIPFixer.fix_broken`),
        so what it leaves installed can differ. What the `install.py` of the nodepack installs is not known.

        A check that cannot be made is a result that failed. A version that an install refuses as
        flagged raises FlaggedInstallNotAllowed and is not downloaded.
        """
        if manager_util.use_unified_resolver:
            return ManagedResult('dependency-changes').fail(
                "With `use_unified_resolver` an install runs no pip command: the requirements of all nodepacks are resolved together at the next start of ComfyUI, and what that changes is not checked.")

        repo_url = None
        if version_spec in ('unknown', 'nightly'):
            try:
                repo_url = await self._get_git_install_url(node_id, version_spec, channel, mode)
            except InvalidChannel as exc:
                return ManagedResult('dependency-changes').fail(exc.reason)
            except LookupError as exc:
                return ManagedResult('dependency-changes').fail(str(exc))

        return await asyncio.to_thread(self._dependency_changes, node_id, version_spec, repo_url)

    def _dependency_changes(self, node_id, version_spec, repo_url):
        result = ManagedResult('dependency-changes')
        # an install leaves a version that is in custom_nodes as it is, or enables it: it runs no pip command
        if self.is_enabled(node_id, version_spec) or self.is_disabled(node_id, version_spec):
            return result

        folder = tempfile.mkdtemp(prefix='cm-dependency-changes-')
        try:
            source = os.path.join(folder, 'nodepack')
            if version_spec in ('unknown', 'nightly'):
                switch = False
                repo_path = self._git_install_path(node_id, version_spec, repo_url)
                if not is_valid_url(repo_url):
                    return result.fail(f"Invalid git url: {git_utils.url_without_credentials(repo_url)}")
                clone_url = git_utils.get_url_for_clone(repo_url)
                try:
                    clone_last_commit(clone_url, source)
                except GitCommandError as e:
                    return result.fail(failure_reason(e))
            else:
                # a switch from another registry version is carried out by the next start of ComfyUI, which reads the requirements itself
                switch = self.is_enabled(node_id, 'cnr') or self.is_disabled(node_id, 'cnr')
                repo_path = os.path.join(get_default_custom_nodes_path(), node_id)
                node_info = self._get_cnr_install_info(node_id, version_spec)
                if node_info is None or not node_info.download_url:
                    return result.fail(f'not available node: {node_id}@{version_spec}')
                try:
                    manager_downloader.download_url(node_info.download_url, folder, 'nodepack.zip')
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
                    # an install runs or puts off no line that the session has run, and the start leaves out a package that is installed
                    if not switch and name_in_a_session(install_args, repo_path, source) in self.processed_install:
                        continue
                    if (switch or is_lazy_install()) and manager_util.is_requirement_installed(install_args[0]):
                        continue
                    try:
                        of_the_line = manager_util.dry_run_install(install_args, source, os.path.dirname(repo_path))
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

    async def _get_git_install_url(self, node_id, version_spec, channel, mode):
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

    async def reinstall_by_id(self, node_id, version_spec, channel=None, mode=None, instant_execution=False, no_deps=False, repo_url=None):
        if 'comfyui-manager' in node_id.lower():
            return ManagedResult('skip').fail(f"ignored: installing '{node_id}'")

        if version_spec in ('unknown', 'nightly'):
            if repo_url is None:
                try:
                    repo_url = await self._get_git_install_url(node_id, version_spec, channel, mode)
                except InvalidChannel as exc:
                    return ManagedResult('fail').fail(exc.reason)
                except LookupError as exc:
                    return ManagedResult('install').fail(str(exc))
            install_path = self._git_install_path(node_id, version_spec, repo_url)
        else:
            try:
                node_info = self._get_cnr_install_info(node_id, version_spec)
            except PermissionError as exc:
                return ManagedResult('install-cnr').fail(str(exc))
            if node_info is None or not node_info.download_url:
                return ManagedResult('install-cnr').fail(f'not available node: {node_id}@{version_spec}')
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
                result = self._install_git(node_id, version_spec, repo_url, instant_execution, no_deps)
            else:
                result = self._cnr_install(node_id, node_info, instant_execution, no_deps, clean_up=cleared_by_the_reinstall)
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


def add_installed_pack(res, folders, fullpath, entry):
    if entry is None:
        return

    name, pack = entry
    invalid_over_another_folder = name in res and pack.get('invalid_installation')
    if not invalid_over_another_folder:
        res[name] = pack
        folders[name] = fullpath


def get_installed_node_packs():
    res = {}
    folders = {}

    for x in get_custom_nodes_paths():
        for y in os.listdir(x):
            if y == '__pycache__' or y == '.disabled':
                continue

            fullpath = os.path.join(x, y)
            add_installed_pack(res, folders, fullpath, installed_pack_entry(fullpath, not y.endswith('.disabled')))

        disabled_dirs = os.path.join(x, '.disabled')
        if os.path.exists(disabled_dirs):
            for y in os.listdir(disabled_dirs):
                if y == '__pycache__':
                    continue

                fullpath = os.path.join(disabled_dirs, y)
                entry = installed_pack_entry(fullpath, False)

                # NOTE: don't add disabled nodepack if there is enabled nodepack
                if entry is not None and entry[0].split('@')[0] not in res:
                    add_installed_pack(res, folders, fullpath, entry)

    created = manager_util.creation_times(folders.values())
    for name, fullpath in folders.items():
        if fullpath in created:
            res[name]['installed_at'] = created[fullpath]

    return res


def refresh_channel_dict():
    if channel_dict is None:
        get_channel_dict()
        

def get_channel_dict():
    global channel_dict
    global valid_channels

    if channel_dict is None:
        channel_dict = {}

        if not os.path.exists(context.manager_channel_list_path):
            shutil.copy(context.channel_list_template_path, context.manager_channel_list_path)

        with open(context.manager_channel_list_path, 'r') as file:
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

    def is_flagged_install_allowed(self, node_id):
        # Restore children use the parent's permission and whitelist directory,
        # even if the CLI resolves a different user directory.
        return manager_security.is_cnr_install_allowed(
            'NodeVersionStatusFlagged', os.environ.get('_COMFYUI_MANAGER_CNR_ALLOW_FLAGGED', 'true') == 'true',
            listen_address=None, node_id=node_id,
            manager_files_path=os.environ.get('_COMFYUI_MANAGER_CNR_WHITELIST_DIR'))

    def run_script(self, cmd, cwd='.', env=None):
        if len(cmd) > 0 and cmd[0].startswith("#"):
            print(f"[ComfyUI-Manager] Unexpected behavior: `{cmd}`")
            return 0

        subprocess.check_call(cmd, cwd=cwd, env={**get_script_env(), **(env or {})})

        return 0


manager_funcs = ManagerFuncs()


# Settings owned by this server; other keys and sections are preserved.
WRITTEN_CONFIG_KEYS = (
    'git_exe',
    'use_uv',
    'use_unified_resolver',
    'channel_url',
    'share_option',
    'bypass_ssl',
    'file_logging',
    'update_policy',
    'windows_selector_event_loop_policy',
    'model_download_by_agent',
    'downgrade_blacklist',
    'security_level',
    'always_lazy_install',
    'network_mode',
    'db_mode',
    'verbose',
    'allow_git_url_install',
    'allow_pip_install',
    'allow_flagged_nodepack_install',
)


def write_config():
    """Persist changed settings through the shared writer."""
    write_config_merged(context.manager_config_path, get_config(), WRITTEN_CONFIG_KEYS)


def read_config():
    try:
        config = configparser.ConfigParser(strict=False, interpolation=None)
        config.read(context.manager_config_path)
        default_conf = config['default']

        def get_bool(key, default_value):
            return default_conf[key].lower() == 'true' if key in default_conf else False

        manager_util.use_uv = default_conf['use_uv'].lower() == 'true' if 'use_uv' in default_conf else False
        manager_util.apply_dependency_management_setting(default_conf.get('dependency_management'))
        # Don't override use_unified_resolver here: prestartup_script.py already reads config
        # and sets this flag, then may reset it to False on resolver fallback.
        # Re-reading from config would undo the fallback.
        manager_util.bypass_ssl = get_bool('bypass_ssl', False)
        manager_util.set_ssl_cert_file(default_conf.get('ssl_cert_file', ''))

        return with_valid_values({
                    'http_channel_enabled': get_bool('http_channel_enabled', False),
                    # read as written: a path of Windows may hold a `%`, which the parser takes as the start of a reference
                    'git_exe': default_conf.get('git_exe', '', raw=True),
                    'git_clone_depth': default_conf.get('git_clone_depth', '0'),
                    'use_uv': get_bool('use_uv', True),
                    'use_unified_resolver': get_bool('use_unified_resolver', False),
                    'channel_url': normalize_channel_url(default_conf.get('channel_url', DEFAULT_CHANNEL)),
                    'default_cache_as_channel_url': get_bool('default_cache_as_channel_url', False),
                    'share_option': default_conf.get('share_option', 'all').lower(),
                    'bypass_ssl': get_bool('bypass_ssl', False),
                    'file_logging': get_bool('file_logging', True),
                    'update_policy': default_conf.get('update_policy', 'stable-comfyui').lower(),
                    'windows_selector_event_loop_policy': get_bool('windows_selector_event_loop_policy', False),
                    'model_download_by_agent': get_bool('model_download_by_agent', False),
                    'downgrade_blacklist': default_conf.get('downgrade_blacklist', '').lower(),
                    'always_lazy_install': get_bool('always_lazy_install', False),
                    'network_mode': default_conf.get('network_mode', NetworkMode.PUBLIC.value).lower(),
                    'security_level': default_conf.get('security_level', SecurityLevel.NORMAL.value).lower(),
                    'db_mode': default_conf.get('db_mode', DBMode.CACHE.value).lower(),
                    'verbose': get_bool('verbose', False),
                    'allow_git_url_install': get_bool('allow_git_url_install', False),
                    'allow_pip_install': get_bool('allow_pip_install', False),
                    'allow_flagged_nodepack_install': get_bool('allow_flagged_nodepack_install', False),
               })

    except Exception as e:
        if os.path.exists(context.manager_config_path):
            logging.warning(f"[ComfyUI-Manager] '{context.manager_config_path}' could not be read ({without_token(repr(e))}); the default settings are used.")

        import importlib.util
        # temporary disable `uv` on Windows by default (https://github.com/Comfy-Org/ComfyUI-Manager/issues/1969)
        manager_util.use_uv = importlib.util.find_spec("uv") is not None and platform.system() != "Windows"
        manager_util.use_unified_resolver = False
        manager_util.bypass_ssl = False
        manager_util.ssl_cert_file = ''

        return {
            'http_channel_enabled': False,
            'git_exe': '',
            'git_clone_depth': 0,
            'use_uv': manager_util.use_uv,
            'use_unified_resolver': False,
            'channel_url': DEFAULT_CHANNEL,
            'default_cache_as_channel_url': False,
            'share_option': 'all',
            'bypass_ssl': manager_util.bypass_ssl,
            'file_logging': True,
            'update_policy': 'stable-comfyui',
            'windows_selector_event_loop_policy': False,
            'model_download_by_agent': False,
            'downgrade_blacklist': '',
            'always_lazy_install': False,
            'network_mode': NetworkMode.PUBLIC.value,
            'security_level': SecurityLevel.NORMAL.value,
            'db_mode': DBMode.CACHE.value,
            'verbose': False,
            'allow_git_url_install': False,
            'allow_pip_install': False,
            'allow_flagged_nodepack_install': False,
        }


def get_config():
    global cached_config

    if cached_config is None:
        # Start tracking changes after the startup configuration is loaded.
        cached_config = DirtyTrackingConfig(read_config())
        if cached_config['http_channel_enabled']:
            print("[ComfyUI-Manager] Warning: http channel enabled, make sure server in secure env")

    return cached_config


def get_remote_name(repo):
    available_remotes = [remote.name for remote in repo.list_remotes()]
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


def switch_to_default_branch(repo):
    remote_name = get_remote_name(repo)

    try:
        if remote_name is None:
            return False

        default_branch = repo.symbolic_ref(f'refs/remotes/{remote_name}/HEAD').replace(f'refs/remotes/{remote_name}/', '')
        repo.checkout(default_branch)
        return True
    except Exception:
        # try checkout master
        # try checkout main if failed
        try:
            repo.checkout(repo.get_head_by_name('master'))
            return True
        except Exception:
            try:
                if remote_name is not None:
                    repo.checkout_new_branch('master', f'{remote_name}/master')
                    return True
            except Exception:
                try:
                    repo.checkout(repo.get_head_by_name('main'))
                    return True
                except Exception:
                    try:
                        if remote_name is not None:
                            repo.checkout_new_branch('main', f'{remote_name}/main')
                            return True
                    except Exception:
                        pass

    print("[ComfyUI Manager] Failed to switch to the default branch")
    return False


def reserve_script(repo_path, install_cmds):
    if not os.path.exists(context.manager_startup_script_path):
        os.makedirs(context.manager_startup_script_path)

    script_path = os.path.join(context.manager_startup_script_path, "install-scripts.txt")
    with open(script_path, "a", encoding="utf-8") as file:
        obj = [repo_path] + install_cmds
        file.write(f"{obj}\n")


def try_rmtree(title, fullpath):
    # Tier 1: retry with delay for transient Windows file locks
    for attempt in range(3):
        try:
            manager_util.force_rmtree(fullpath)
            return
        except OSError:
            if attempt < 2:
                time.sleep(1)

    # Tier 2: rename into .disabled/.trash/ so scanner ignores it
    trash_dir = os.path.join(os.path.dirname(fullpath), '.disabled', '.trash')
    os.makedirs(trash_dir, exist_ok=True)
    trash = os.path.join(trash_dir, os.path.basename(fullpath) + f'_{uuid.uuid4().hex[:8]}')
    try:
        os.rename(fullpath, trash)
        shutil.rmtree(trash, ignore_errors=True)
        if not os.path.exists(trash):
            return
        # Rename succeeded but delete failed — schedule trash path for lazy delete
        logging.warning(f"[ComfyUI-Manager] Renamed '{fullpath}' to '{trash}' but could not delete; scheduled for restart.")
        reserve_script(title, ["#LAZY-DELETE-NODEPACK", trash])
        return
    except OSError:
        pass

    # Tier 3: lazy delete on restart (ComfyUI GUI fallback)
    logging.warning(f"[ComfyUI-Manager] An error occurred while deleting '{fullpath}', so it has been scheduled for deletion upon restart.")
    reserve_script(title, ["#LAZY-DELETE-NODEPACK", fullpath])


def is_lazy_install():
    """Whether an install puts its pip commands off to the next start of ComfyUI."""
    return platform.system() == "Windows" or get_config()['always_lazy_install']


def name_in_a_session(install_args, repo_path, files):
    """The name by which a session remembers that it ran a requirements line for the nodepack of repo_path, whose files are in `files`.

    A line that names a path of the nodepack is another line for each nodepack.
    """
    name = ' '.join(install_args)
    if any(os.path.exists(os.path.join(files, re.split(r'[\[;]', arg)[0].strip())) for arg in install_args):
        return f'{repo_path}: {name}'
    return name


def try_install_script(url, repo_path, install_cmd, instant_execution=False):
    if not instant_execution and ((len(install_cmd) > 0 and install_cmd[0].startswith('#')) or is_lazy_install()):
        reserve_script(repo_path, install_cmd)
        return True
    else:
        requirement = manager_util.pip_install_requirement(install_cmd)
        if requirement is not None and is_blacklisted(requirement):
            print(f"[ComfyUI-Manager] skip black listed pip installation: '{requirement}'")
            return True

        if manager_util.is_reinstall(install_cmd):
            code = manager_util.reinstall(install_cmd, lambda cmd: manager_funcs.run_script(cmd, cwd=repo_path))
        else:
            print(f"\n## ComfyUI-Manager: EXECUTE => {install_cmd}")
            code = manager_funcs.run_script(install_cmd, cwd=repo_path)

        if code != 0:
            if url is None:
                url = os.path.dirname(repo_path)
            print(f"install script failed: {url}")
            return False

        return True


# use subprocess to avoid file system lock by git (Windows)
def __win_check_git_update(path, do_fetch=False, do_update=False):
    if do_fetch:
        command = [sys.executable, context.git_script_path, "--fetch", path]
    elif do_update:
        command = [sys.executable, context.git_script_path, "--pull", path]
    else:
        command = [sys.executable, context.git_script_path, "--check", path]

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
            process.communicate()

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

    if do_update:
        if "CUSTOM NODE PULL: Success" in output:
            process.wait()
            print(f"\x1b[2K\rUpdated: {path}")
            return True, True    # updated
        elif "CUSTOM NODE PULL: None" in output:
            process.wait()
            return False, True   # there is no update
        else:
            print(f"\x1b[2K\rUpdate error: {path}")
            process.wait()
            return False, False  # update failed
    else:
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
    command = [sys.executable, context.git_script_path, "--pull", path]
    process = subprocess.Popen(command, env=get_script_env(), cwd=get_default_custom_nodes_path())
    if process.wait() != 0:
        raise ValueError(f"Failed to pull: {path}")


def execute_install_script(url, repo_path, lazy_mode=False, instant_execution=False, no_deps=False):
    install_script_path = os.path.join(repo_path, "install.py")
    requirements_path = os.path.join(repo_path, "requirements.txt")

    if lazy_mode:
        install_cmd = ["#LAZY-INSTALL-SCRIPT",  sys.executable]
        try_install_script(url, repo_path, install_cmd)
    else:
        if not no_deps and manager_util.use_unified_resolver:
            # Unified mode: skip per-node pip install (deps resolved at startup batch)
            logging.info("[UnifiedDepResolver] deps deferred to startup batch resolution for %s", repo_path)
        elif os.path.exists(requirements_path) and not no_deps:
            print("Install: pip packages")
            pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), context.comfy_path, context.manager_files_path)
            for line in manager_util.read_requirements_lines(requirements_path):
                install_args = manager_util.pip_install_args(line, cm_global.pip_overrides)
                if install_args:
                    try_install_script(url, repo_path, manager_util.make_pip_cmd(["install", *install_args]), instant_execution=instant_execution)
            pip_fixer.fix_broken()

        if os.path.exists(install_script_path):
            print("Install: install script")
            install_cmd = [sys.executable, "install.py"]
            try_install_script(url, repo_path, install_cmd, instant_execution=instant_execution)

    return True


def install_manager_requirements(repo_path):
    """
    Install packages from manager_requirements.txt if it exists.
    This is specifically for ComfyUI's manager_requirements.txt.
    """
    if os.environ.get("COMFYUI_MANAGER_SKIP_MANAGER_REQUIREMENTS", "").lower() in ("1", "true", "yes"):
        logging.info("[ComfyUI-Manager] Skipping manager_requirements.txt install (COMFYUI_MANAGER_SKIP_MANAGER_REQUIREMENTS set)")
        return

    manager_requirements_path = os.path.join(repo_path, "manager_requirements.txt")
    if not os.path.exists(manager_requirements_path):
        return

    logging.info("[ComfyUI-Manager] Installing manager_requirements.txt")
    with open(manager_requirements_path, "r") as f:
        for line in f:
            install_args = manager_util.pip_install_args(line, {})
            if install_args:
                subprocess.run(manager_util.make_pip_cmd(["install", *install_args]))


def git_repo_update_check_with(path, do_fetch=False, do_update=False, no_deps=False):
    """

    perform update check for git custom node
    and fetch or update if flag is on

    :param path: path to git custom node
    :param do_fetch: do fetch during check
    :param do_update: do update during check
    :param no_deps: don't install dependencies
    :return: update state * success
    """
    if do_fetch:
        orig_print(f"\x1b[2K\rFetching: {path}", end='')
    elif do_update:
        orig_print(f"\x1b[2K\rUpdating: {path}", end='')

    # Check if the path is a git repository
    if not os.path.exists(os.path.join(path, '.git')):
        raise ValueError(f'[ComfyUI-Manager] Not a valid git repository: {path}')

    if platform.system() == "Windows":
        updated, success = __win_check_git_update(path, do_fetch, do_update)
        if updated and success:
            execute_install_script(None, path, lazy_mode=True, no_deps=no_deps)
        return updated, success
    else:
        # Fetch the latest commits from the remote repository
        with open_repo(path) as repo:
            remote_name = get_remote_name(repo)

            if remote_name is None:
                raise ValueError(f"No remotes are configured for this repository: {path}")

            remote = repo.get_remote(remote_name)

            if not do_update and repo.head_is_detached:
                if do_fetch:
                    remote.fetch()

                return True, True  # detached branch is treated as updatable

            if repo.head_is_detached:
                if not switch_to_default_branch(repo):
                    raise ValueError(f"Failed to switch detached branch to default branch: {path}")

            branch_name = repo.active_branch_name

            # Get the current commit hash
            commit_hash = repo.head_commit_hexsha

            if do_fetch or do_update:
                remote.fetch()

            if do_update:
                if repo.is_dirty():
                    print(f"\nSTASH: '{path}' is dirty.")
                    repo.stash()

                if not repo.has_ref(f'{remote_name}/{branch_name}'):
                    if not switch_to_default_branch(repo):
                        raise ValueError(f"Failed to switch to default branch while updating: {path}")

                    branch_name = repo.active_branch_name

                if repo.has_ref(f'{remote_name}/{branch_name}'):
                    remote_commit_hash = repo.get_ref_commit_hexsha(f'{remote_name}/{branch_name}')
                else:
                    return False, False

                if commit_hash == remote_commit_hash:
                    return False, True

                try:
                    try:
                        repo.pull_ff_only()
                    except GitCommandError:
                        backup_name = get_backup_branch_name(repo)
                        repo.create_backup_branch(backup_name)
                        logging.info(f"[ComfyUI-Manager] Cannot fast-forward. Backup created: {backup_name}")
                        repo.reset_hard(f'{remote_name}/{branch_name}')
                        logging.info(f"[ComfyUI-Manager] Reset to {remote_name}/{branch_name}")

                    repo.submodule_update()
                    new_commit_hash = repo.head_commit_hexsha

                    if commit_hash != new_commit_hash:
                        execute_install_script(None, path, no_deps=no_deps)
                        print(f"\x1b[2K\rUpdated: {path}")
                        return True, True
                    else:
                        return False, False

                except Exception as e:
                    print(f"\nUpdating failed: {path}\n{e}", file=sys.stderr)
                    return False, False

            if repo.head_is_detached:
                return True, True

            # Get commit hash of the remote branch
            branch_name = repo.active_branch_name

            if repo.has_ref(f'{remote_name}/{branch_name}'):
                remote_commit_hash = repo.get_ref_commit_hexsha(f'{remote_name}/{branch_name}')
            else:
                return True, True  # Assuming there's an update if it's not the default branch.

            # Compare the commit hashes to determine if the local repository is behind the remote repository
            if commit_hash != remote_commit_hash:
                # Get the commit dates
                commit_date = repo.head_commit_datetime
                remote_commit_date = repo.get_ref_commit_datetime(f'{remote_name}/{branch_name}')

                # Compare the commit dates to determine if the local repository is behind the remote repository
                if commit_date < remote_commit_date:
                    return True, True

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
        if result.scheme and result.netloc:
            return True
    except ValueError:
        # What cannot be parsed, as a host with a bracket that is not closed,
        # is not such a URL.
        pass

    # Check for SSH git URL format
    if SSH_URL_PATTERN.match(url):
        return True

    return False


async def gitclone_install(url, instant_execution=False, msg_prefix='', no_deps=False):
    await unified_manager.reload('cache')
    await unified_manager.get_custom_nodes('default', 'cache')

    given_url, url = url, git_utils.url_without_credentials(url)

    print(f"{msg_prefix}Install: {url}")

    result = ManagedResult('install-git')

    if not is_valid_url(url):
        return result.fail(f"Invalid git url: '{url}'")

    if url.endswith("/"):
        url = url[:-1]
    clone_progress = None
    try:
        cnr = unified_manager.get_cnr_by_repo(url)
        if cnr:
            cnr_id = cnr['id']
            return await unified_manager.install_by_id(cnr_id, version_spec='nightly', channel='default', mode='cache', instant_execution=instant_execution, no_deps=no_deps, repo_url=url)
        else:
            new_url, commit_id = git_utils.extract_url_and_commit_id(url)
            if commit_id != "":
                url = new_url
            repo_name = unknown_node_id(url)

            # NOTE: Keep original name as possible if unknown node
            # node_dir = f"{repo_name}@unknown"
            node_dir = repo_name

            repo_path = os.path.join(get_default_custom_nodes_path(), node_dir)

            if os.path.exists(repo_path):
                return result.fail(f"Already exists: '{repo_path}'")

            for custom_nodes_dir in get_custom_nodes_paths():
                disabled_repo_path1 = os.path.join(custom_nodes_dir, '.disabled', node_dir)
                disabled_repo_path2 = os.path.join(custom_nodes_dir, repo_name+'.disabled')  # old style

                if os.path.exists(disabled_repo_path1):
                    return result.fail(f"Already exists (disabled): '{disabled_repo_path1}'")

                if os.path.exists(disabled_repo_path2):
                    return result.fail(f"Already exists (disabled): '{disabled_repo_path2}'")

            # an earlier install of the URL can have cloned it into a folder of another name
            installed = unified_manager.unknown_folders_of(repo_name)
            if installed:
                return result.fail(f"Already exists: '{installed[0]}'")

            print(f"CLONE into '{repo_path}'")

            # Clone the repository from the remote URL
            clone_url = git_utils.get_url_for_clone(url)
            credentials = git_utils.credentials_of(given_url)

            depth = 0 if commit_id else get_config()['git_clone_depth']

            cloned = False
            try:
                if not instant_execution and platform.system() == 'Windows':
                    res = manager_funcs.run_script([sys.executable, context.git_script_path, "--clone", get_default_custom_nodes_path(), clone_url, repo_path] + ([commit_id] if commit_id else (['--depth', str(depth)] if depth else [])), cwd=get_default_custom_nodes_path(), env=environment_with_credentials(credentials))
                    if res != 0:
                        return result.fail(f"Failed to clone '{clone_url}' into  '{repo_path}'")
                else:
                    clone_progress = GitProgress()
                    repo = clone_repo(clone_url, repo_path, progress=clone_progress, credentials=credentials, depth=depth)
                    try:
                        if commit_id!= "":
                            repo.checkout(commit_id)
                            repo.submodule_update()

                        repo.clear_cache()
                    finally:
                        repo.close()
                cloned = True
            finally:
                if not cloned and os.path.exists(repo_path):
                    try_rmtree(url, repo_path)

            execute_install_script(url, repo_path, instant_execution=instant_execution, no_deps=no_deps)
            print("Installation was successful.")
            return result.with_target(repo_path)

    except Exception as e:
        traceback.print_exc()
        print(f"Install(git-clone) error[1]: {url} / {e}", file=sys.stderr)
        return result.fail(f"Install(git-clone)[1] error: {url} / {failure_reason(e, clone_progress)}")


def git_pull(path):
    # Check if the path is a git repository
    if not os.path.exists(os.path.join(path, '.git')):
        raise ValueError('Not a git repository')

    # Pull the latest changes from the remote repository
    if platform.system() == "Windows":
        return __win_check_git_pull(path)
    else:
        with open_repo(path) as repo:
            untracked = repo.untracked_files()
            stashed = False
            if repo.is_dirty():
                print(f"STASH: '{path}' is dirty.")
                stashed = repo.stash()

            new_commit = None
            try:
                if repo.head_is_detached:
                    if not switch_to_default_branch(repo):
                        raise ValueError(f"Failed to switch to default branch while pulling: {path}")

                branch_name = repo.active_branch_name
                commit_hash = repo.head_commit_hexsha
                remote_name = repo.get_tracking_remote_name()
                new_commit = f'{remote_name}/{branch_name}'

                try:
                    repo.pull_ff_only()
                except GitCommandError:
                    backup_name = get_backup_branch_name(repo)
                    repo.create_backup_branch(backup_name)
                    logging.info(f"[ComfyUI-Manager] Cannot fast-forward. Backup created: {backup_name}")
                    repo.reset_hard(new_commit)
                    logging.info(f"[ComfyUI-Manager] Reset to {new_commit}")

                try:
                    repo.submodule_update()
                except Exception:
                    repo.undo_pull(commit_hash)
                    raise
            except Exception as e:
                try:
                    repo.put_back(new_commit, untracked, stashed)
                except Exception:
                    if stashed:
                        raise ValueError(f"{failure_reason(e)} / The local changes are in the git stash of '{path}'") from e
                raise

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

            if mode == "remote" and get_config()['network_mode'] != 'offline' and manager_util.is_manager_pip_package():
                try:
                    json_obj = await manager_util.get_data(uri)
                    manager_util.write_cache_file(cache_uri, json_obj)
                    return json_obj
                except Exception as e:
                    print(f"[ComfyUI-Manager] Due to a network error, switching to cache mode.\n=> {filename} @ {channel_url}/{mode}\n=> {e}")

            if get_config()['network_mode'] == 'offline' or manager_util.is_manager_pip_package():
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
        print(f"[ComfyUI-Manager] Due to a network error, switching to local mode.\n=> {filename} @ {channel_url}/{mode}\n=> {e}")
        uri = os.path.join(manager_util.comfyui_manager_path, filename)
        json_obj = await manager_util.get_data(uri)

    return json_obj


def gitclone_fix(files, instant_execution=False, no_deps=False):
    print(f"Try fixing: {files}")
    for url in files:
        if not is_valid_url(url):
            print(f"Invalid git url: '{url}'")
            return False

        if url.endswith("/"):
            url = url[:-1]
        try:
            repo_name = os.path.splitext(os.path.basename(url))[0]
            repo_path = os.path.join(get_default_custom_nodes_path(), repo_name)

            if os.path.exists(repo_path+'.disabled'):
                repo_path = repo_path+'.disabled'

            if not execute_install_script(url, repo_path, instant_execution=instant_execution, no_deps=no_deps):
                return False

        except Exception as e:
            print(f"Fix(git-clone) error: {url} / {e}", file=sys.stderr)
            return False

    print(f"Attempt to fixing '{files}' is done.")
    return True


def pip_install(packages):
    install_cmd = ['#FORCE'] + manager_util.make_pip_cmd(["install", '-U']) + packages
    try_install_script('pip install via manager', '..', install_cmd)


def rmtree(path):
    retry_count = 3

    while True:
        try:
            retry_count -= 1

            if platform.system() == "Windows":
                manager_funcs.run_script(['attrib', '-R', path + '\\*', '/S'])
            shutil.rmtree(path)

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
                dir_name:str = os.path.splitext(os.path.basename(url))[0].replace(".git", "")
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


def gitclone_update(files, instant_execution=False, skip_script=False, msg_prefix="", no_deps=False):
    import os

    print(f"{msg_prefix}Update: {files}")
    for url in files:
        if url.endswith("/"):
            url = url[:-1]
        try:
            for custom_nodes_dir in get_default_custom_nodes_path():
                repo_name = os.path.splitext(os.path.basename(url))[0].replace(".git", "")
                repo_path = os.path.join(custom_nodes_dir, repo_name)

                if os.path.exists(repo_path+'.disabled'):
                    repo_path = repo_path+'.disabled'

                elif os.path.exists(os.path.join(get_default_custom_nodes_path(), "disabled", repo_name)):
                    repo_path = os.path.join(get_default_custom_nodes_path(), "disabled", repo_name)

                if not os.path.exists(repo_path):
                    continue

                git_pull(repo_path)

                if not skip_script:
                    if instant_execution:
                        if not execute_install_script(url, repo_path, lazy_mode=False, instant_execution=True, no_deps=no_deps):
                            return False
                    else:
                        if not execute_install_script(url, repo_path, lazy_mode=True, no_deps=no_deps):
                            return False

                break  # for safety

        except Exception as e:
            print(f"Update(git-clone) error: {url} / {e}", file=sys.stderr)
            return False

    if not skip_script:
        print("Update was successful.")
    return True


def update_to_stable_comfyui(repo_path):
    try:
        with open_repo(repo_path) as repo:
            repo.get_remote(get_remote_name(repo)).fetch()

            versions, current_tag, latest_tag = get_comfyui_versions(repo)

            if latest_tag is None:
                logging.info("[ComfyUI-Manager] Unable to update to the stable ComfyUI version.")
                return "fail", None

            tag_ref = next((t for t in repo.list_tags() if t.name == latest_tag), None)
            if tag_ref is None:
                logging.info(f"[ComfyUI-Manager] Unable to locate tag '{latest_tag}' in repository.")
                return "fail", None

            if repo.head_commit_equals(tag_ref.commit):
                return "skip", None
            else:
                logging.info(f"[ComfyUI-Manager] Updating ComfyUI: {current_tag} -> {latest_tag}")
                repo.checkout(tag_ref.name)
                execute_install_script("ComfyUI", repo_path, instant_execution=False, no_deps=False)
                return 'updated', latest_tag
    except Exception:
        traceback.print_exc()
        return "fail", None
            

def update_path(repo_path, instant_execution=False, no_deps=False):
    if not os.path.exists(os.path.join(repo_path, '.git')):
        return "fail"

    # version check
    with open_repo(repo_path) as repo:
        is_switched = False
        if repo.head_is_detached:
            if not switch_to_default_branch(repo):
                return "fail"
            else:
                is_switched = True

        branch_name = repo.active_branch_name

        try:
            remote_name = repo.get_tracking_remote_name()
        except Exception:
            print(f"[ComfyUI-Manager] There is no tracking branch ({branch_name})")
            remote_name = get_remote_name(repo)
        remote = repo.get_remote(remote_name)

        try:
            remote.fetch()
        except Exception as e:
            if 'detected dubious' in str(e):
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
                    return "fail"
            else:
                raise

        commit_hash = repo.head_commit_hexsha

        if repo.has_ref(f'{remote_name}/{branch_name}'):
            remote_commit_hash = repo.get_ref_commit_hexsha(f'{remote_name}/{branch_name}')
        else:
            return "fail"

        if commit_hash != remote_commit_hash:
            git_pull(repo_path)
            execute_install_script("ComfyUI", repo_path, instant_execution=instant_execution, no_deps=no_deps)
            return "updated"
        elif is_switched:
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


def check_state_of_git_node_pack_single(item, do_fetch=False, do_update_check=True, do_update=False):
    if item['version'] == 'unknown':
        dir_path = unified_manager.unknown_active_nodes.get(item['id'])[1]
    elif item['version'] == 'nightly':
        dir_path = unified_manager.active_nodes.get(item['id'])[1]
    else:
        # skip CNR nodes
        dir_path = None

    if dir_path and os.path.exists(dir_path):
        if do_update_check:
            try:
                update_state, success = git_repo_update_check_with(dir_path, do_fetch, do_update)
                if (do_update_check or do_update) and update_state:
                    item['update-state'] = 'true'
                elif do_update and not success:
                    item['update-state'] = 'fail'
            except Exception:
                print(f"[ComfyUI-Manager] Failed to check state of the git nodepack: {dir_path}")


def get_installed_pip_packages():
    # extract pip package infos
    cmd = manager_util.make_pip_cmd(['freeze'])
    pips = subprocess.check_output(cmd, text=True).split('\n')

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
    repo_path = context.comfy_path

    comfyui_commit_hash = None
    if not custom_nodes_only:
        if os.path.exists(os.path.join(repo_path, '.git')):
            with open_repo(repo_path) as repo:
                comfyui_commit_hash = repo.head_commit_hexsha
        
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
                except Exception:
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
        date_time_format = get_timestamp_for_path()
        file_name = f"{date_time_format}_{postfix}"

        path = os.path.join(context.manager_snapshot_path, f"{file_name}.json")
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


async def extract_nodes_from_workflow(filepath, mode='local', channel_url='default'):
    # prepare json data
    workflow = None
    if filepath.endswith('.json'):
        with open(filepath, "r", encoding="UTF-8", errors="ignore") as json_file:
            try:
                workflow = json.load(json_file)
            except Exception:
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
                except Exception:
                    print(f"This is not a valid .png file containing a ComfyUI workflow: {filepath}")
                    exit(-1)

    if workflow is None:
        print(f"Invalid workflow file: {filepath}")
        exit(-1)

    # extract nodes
    node_identities = {}

    def extract_nodes(sub_workflow):
        for x in sub_workflow['nodes']:
            node_name = x.get('type')

            # skip virtual nodes
            if node_name in ['Reroute', 'Note']:
                continue

            if node_name is not None and not (node_name.startswith('workflow/') or node_name.startswith('workflow>')):
                node_identities.setdefault(node_name, set()).add(workflow_deps.recorded_identity(x))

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

    for node_name, identities in node_identities.items():
        for cnr_id, aux_id in identities:
            ext = workflow_deps.resolve_node_extension(node_name, cnr_id, aux_id, rext_map, preemption_map, patterns, unified_manager.cnr_map)

            if ext == 'https://github.com/comfyanonymous/ComfyUI':
                pass
            elif ext is not None:
                used_exts.add(ext)
            else:
                unknown_nodes.add(node_name)

    return used_exts, unknown_nodes


def unzip(model_path):
    if not os.path.exists(model_path):
        print(f"[ComfyUI-Manager] unzip: File not found: {model_path}")
        return False

    base_dir = os.path.dirname(model_path)
    filename = os.path.basename(model_path)
    target_dir = os.path.join(base_dir, filename[:-4])

    os.makedirs(target_dir, exist_ok=True)

    with zipfile.ZipFile(model_path, 'r') as zip_ref:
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
    return True


def map_to_unified_keys(json_obj):
    res = {}
    for k, v in json_obj.items():
        cnr = unified_manager.get_cnr_by_repo(k)
        if cnr:
            res[cnr['id']] = v
        else:
            res[k] = v

    return res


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
                        description=description, state=state, updatable=updatable, version=ver)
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
        except Exception:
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
                    ps = unified_manager.cnr_switch_version(x[0], x[1], instant_execution=True, no_deps=True, return_postinstall=False)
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
                    ps = await unified_manager.install_by_id(k, version_spec=v, instant_execution=True, return_postinstall=True)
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
                        res = unified_manager._install_git(pack_id, 'nightly', git_info[x]['clone_url'], instant_execution=True, no_deps=False, return_postinstall=True, whole_history=True)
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
        res = unified_manager.repo_install(git_info[repo_url]['clone_url'], to_path, instant_execution=True, no_deps=False, return_postinstall=True, whole_history=True)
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


def get_comfyui_versions(repo=None):
    created_repo = repo is None
    repo = repo or open_repo(context.comfy_path)

    try:
        remote_name = get_remote_name(repo)

        def normalize_describe(tag_name):
            if not tag_name:
                return None
            base = tag_name.split('-', 1)[0]
            return base if parse_semver(base) else None

        # Collect semver tags and sort descending (highest first)
        semver_tags = []
        for tag in repo.list_tags():
            semver = parse_semver(tag.name)
            if semver:
                semver_tags.append((semver, tag.name))
        semver_tags.sort(key=lambda x: x[0], reverse=True)
        semver_tags = [name for _, name in semver_tags]

        latest_tag = semver_tags[0] if semver_tags else None

        described = repo.describe_tags() or ''

        exact_tag = repo.describe_tags(exact_match=True) or ''

        head_is_default = False
        if remote_name:
            try:
                default_head_ref = repo.get_ref_object(f'{remote_name}/HEAD')
                default_commit = default_head_ref.reference.commit
                head_is_default = repo.head_commit_equals(default_commit)
            except Exception:
                # Fallback: compare directly with master branch
                try:
                    if 'master' in [h.name for h in repo.list_heads()]:
                        head_is_default = repo.head_commit_equals(repo.get_head_by_name('master').commit)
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
    finally:
        if created_repo:
            repo.close()


def is_comfyui_downgrade(tag):
    if tag == 'nightly':
        return False

    with open_repo(context.comfy_path) as repo:
        described = repo.describe_tags() or ''

    release, _, commits_after_release = described.partition('-')
    current = parse_semver(release)
    target = parse_semver(tag)
    if current is None or target is None:
        return True

    return target <= current if commits_after_release else target < current


def switch_comfyui(tag):
    with open_repo(context.comfy_path) as repo:
        if tag == 'nightly':
            repo.checkout('master')
            remote_name = repo.get_tracking_remote_name()
            repo.get_remote(remote_name).pull()
            print("[ComfyUI-Manager] ComfyUI version is switched to the latest 'master' version")
        else:
            repo.checkout(tag)
            print(f"[ComfyUI-Manager] ComfyUI version is switched to '{tag}'")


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
        repo.submodule_update(init=False)


def repo_switch_commit(repo_path, commit_hash):
    if commit_hash == 'unknown':
        return False

    try:
        with open_repo(repo_path) as repo:
            if repo.head_commit_hexsha != commit_hash:
                repo.fetch_commit(commit_hash)
                repo.checkout(commit_hash)
                repo.submodule_update()
                return True

            redo_submodule_update(repo, repo_path)
            return False
    except Exception as e:
        logging.error(f"[ComfyUI-Manager] Failed to check out '{repo_path}' at {commit_hash}: {e}")
        return None
