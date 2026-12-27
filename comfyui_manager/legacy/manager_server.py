import traceback

import folder_paths
import locale
import subprocess  # don't remove this
import concurrent
import nodes
import os
import sys
import threading
import uuid
import re
import shutil
import git
from datetime import datetime

from server import PromptServer
import logging
import asyncio
from collections import deque

from . import manager_core as core
from . import html_utils
from ..common import manager_util
from ..common import cm_global
from ..common import manager_downloader
from ..common import context
from ..common import manager_security
from ..common import reserved_actions
from ..common import git_utils
from ..common.git_compat import setup_git_environment


logging.info(f"### Loading: ComfyUI-Manager ({core.version_str})")

if not manager_util.is_manager_pip_package():
    network_mode_description = "offline"
else:
    network_mode_description = core.get_config()['network_mode']
logging.info("[ComfyUI-Manager] network_mode: " + network_mode_description)

comfy_ui_hash = "-"
comfyui_tag = None

from ..common.security_messages import (
    SECURITY_MESSAGE_MIDDLE,
    SECURITY_MESSAGE_MIDDLE_P,
    SECURITY_MESSAGE_HIGH_P,
    SECURITY_MESSAGE_GENERAL,
    SECURITY_MESSAGE_NORMAL_MINUS_MODEL,
)
SECURITY_MESSAGE_FLAG_GIT_URL = "ERROR: This action requires BOTH: (1) 'allow_git_url_install = true' in config.ini ([default] section), AND (2) a network position the Manager treats as private - either ComfyUI launched with a loopback '--listen' (any 127.x.x.x address, or ::1), OR 'network_mode = personal_cloud' in config.ini. Currently listening on {listen} with network_mode = {network_mode}. Both values are read once at ComfyUI startup, so changing either one needs a restart, done with the server down: STOP ComfyUI, change the setting, then start it again. Both are independent of security_level. Please contact the administrator.\nReference: https://github.com/Comfy-Org/ComfyUI-Manager#security-policy"
SECURITY_MESSAGE_FLAG_PIP = "ERROR: This action requires BOTH: (1) 'allow_pip_install = true' in config.ini ([default] section), AND (2) a network position the Manager treats as private - either ComfyUI launched with a loopback '--listen' (any 127.x.x.x address, or ::1), OR 'network_mode = personal_cloud' in config.ini. Currently listening on {listen} with network_mode = {network_mode}. Both values are read once at ComfyUI startup, so changing either one needs a restart, done with the server down: STOP ComfyUI, change the setting, then start it again. Both are independent of security_level. Please contact the administrator.\nReference: https://github.com/Comfy-Org/ComfyUI-Manager#security-policy"

routes = PromptServer.instance.routes

def handle_stream(stream, prefix):
    stream.reconfigure(encoding=locale.getpreferredencoding(), errors='replace')
    for msg in stream:
        if prefix == '[!]' and ('it/s]' in msg or 's/it]' in msg) and ('%|' in msg or 'it [' in msg):
            if msg.startswith('100%'):
                print('\r' + msg, end="", file=sys.stderr),
            else:
                print('\r' + msg[:-1], end="", file=sys.stderr),
        else:
            if prefix == '[!]':
                print(prefix, msg, end="", file=sys.stderr)
            else:
                print(prefix, msg, end="")


from comfy.cli_args import args

def is_loopback(address):
    import ipaddress
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False

is_local_mode = is_loopback(args.listen)


model_dir_name_map = {
    "checkpoints": "checkpoints",
    "checkpoint": "checkpoints",
    "unclip": "checkpoints",
    "text_encoders": "text_encoders",
    "clip": "text_encoders",
    "vae": "vae",
    "lora": "loras",
    "t2i-adapter": "controlnet",
    "t2i-style": "controlnet",
    "controlnet": "controlnet",
    "clip_vision": "clip_vision",
    "gligen": "gligen",
    "upscale": "upscale_models",
    "embedding": "embeddings",
    "embeddings": "embeddings",
    "unet": "diffusion_models",
    "diffusion_model": "diffusion_models",
}


def is_allowed_security_level(level):
    is_personal_cloud = core.get_config()['network_mode'].lower() == 'personal_cloud'

    if level == 'block':
        return False
    elif level == 'high+':
        if is_local_mode:
            return core.get_config()['security_level'] in ['weak', 'normal-']
        elif is_personal_cloud:
            return core.get_config()['security_level'] == 'weak'
        else:
            return False
    elif level == 'high':
        if is_local_mode:
            return core.get_config()['security_level'] in ['weak', 'normal-']
        else:
            return core.get_config()['security_level'] == 'weak'
    elif level == 'middle+':
        if is_local_mode or is_personal_cloud:
            return core.get_config()['security_level'] in ['weak', 'normal', 'normal-']
        else:
            return False
    elif level == 'middle':
        return core.get_config()['security_level'] in ['weak', 'normal', 'normal-']
    else:
        return True


def _dedicated_install_allowed(flag_key: str) -> bool:
    """goal265: P-direct gate for the dedicated install flags (spec §1.2).

    allowed iff config[flag_key] AND (loopback listener OR
    network_mode == 'personal_cloud') — fully decoupled from security_level.
    Resolves config through the LEGACY reader and delegates the pure
    predicate to common/manager_security (which stays config-import-free).
    """
    return manager_security.is_dedicated_install_allowed(
        core.get_config()[flag_key], args.listen, core.get_config()['network_mode'])


async def get_risky_level(files, pip_packages):
    json_data1 = await core.get_data_by_mode('local', 'custom-node-list.json')
    json_data2 = await core.get_data_by_mode('cache', 'custom-node-list.json', channel_url=core.DEFAULT_CHANNEL)

    all_urls = set()
    for x in json_data1['custom_nodes'] + json_data2['custom_nodes']:
        all_urls.update(x.get('files', []))

    for x in files:
        if x not in all_urls:
            return "high+"

    all_pip_packages = set()
    for x in json_data1['custom_nodes'] + json_data2['custom_nodes']:
        all_pip_packages.update(x.get('pip', []))

    for p in pip_packages:
        if p not in all_pip_packages:
            return "block"

    return "middle+"


class ManagerFuncsInComfyUI(core.ManagerFuncs):
    def is_flagged_install_allowed(self, node_id):
        return manager_security.is_cnr_install_allowed(
            'NodeVersionStatusFlagged', core.get_config()['allow_flagged_nodepack_install'], args.listen,
            node_id=node_id, manager_files_path=context.manager_files_path)

    def run_script(self, cmd, cwd='.', env=None):
        if len(cmd) > 0 and cmd[0].startswith("#"):
            logging.error(f"[ComfyUI-Manager] Unexpected behavior: `{cmd}`")
            return 0

        process = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1, env={**core.get_script_env(), **(env or {})})

        stdout_thread = threading.Thread(target=handle_stream, args=(process.stdout, ""))
        stderr_thread = threading.Thread(target=handle_stream, args=(process.stderr, "[!]"))

        stdout_thread.start()
        stderr_thread.start()

        stdout_thread.join()
        stderr_thread.join()

        return process.wait()


core.manager_funcs = ManagerFuncsInComfyUI()

from comfyui_manager.common.manager_downloader import download_url, download_url_with_agent

context.comfy_path = os.path.dirname(folder_paths.__file__)
core.js_path = os.path.join(context.comfy_path, "web", "extensions")

local_db_model = os.path.join(manager_util.comfyui_manager_path, "model-list.json")
local_db_custom_node_list = os.path.join(manager_util.comfyui_manager_path, "custom-node-list.json")
local_db_extension_node_mappings = os.path.join(manager_util.comfyui_manager_path, "extension-node-map.json")


ALLOWED_UPDATE_POLICIES = ('stable', 'stable-comfyui', 'nightly', 'nightly-comfyui')
ALLOWED_DEPENDENCY_POLICIES = ('none', 'ask')
ALLOWED_DB_MODES = ('cache', 'channel', 'local', 'remote')


def set_update_policy(mode):
    if mode not in ALLOWED_UPDATE_POLICIES:
        raise ValueError(f"Invalid update_policy {mode!r}; must be one of {ALLOWED_UPDATE_POLICIES}")
    core.get_config()['update_policy'] = mode

def set_dependency_policy(mode):
    if mode not in ALLOWED_DEPENDENCY_POLICIES:
        raise ValueError(f"Invalid dependency_policy {mode!r}; must be one of {ALLOWED_DEPENDENCY_POLICIES}")
    core.get_config()['dependency_policy'] = mode

def set_db_mode(mode):
    if mode not in ALLOWED_DB_MODES:
        raise ValueError(f"Invalid db_mode {mode!r}; must be one of {ALLOWED_DB_MODES}")
    core.get_config()['db_mode'] = mode

def print_comfyui_version():
    global comfy_ui_hash
    global comfyui_tag

    is_detached = False
    try:
        repo = core.Repo(os.path.dirname(folder_paths.__file__))
        core.comfy_ui_revision = len(list(repo.iter_commits('HEAD')))

        comfy_ui_hash = repo.head.commit.hexsha
        cm_global.variables['comfyui.revision'] = core.comfy_ui_revision

        core.comfy_ui_commit_datetime = repo.head.commit.committed_datetime
        cm_global.variables['comfyui.commit_datetime'] = core.comfy_ui_commit_datetime

        is_detached = repo.head.is_detached
        current_branch = repo.active_branch.name

        comfyui_tag = context.get_comfyui_tag()

        try:
            if not os.environ.get('__COMFYUI_DESKTOP_VERSION__') and core.comfy_ui_commit_datetime.date() < core.comfy_ui_required_commit_datetime.date():
                logging.warning(f"\n\n## [WARN] ComfyUI-Manager: Your ComfyUI version ({core.comfy_ui_revision})[{core.comfy_ui_commit_datetime.date()}] is too old. Please update to the latest version. ##\n\n")
        except Exception:
            pass

        # process on_revision_detected -->
        if 'cm.on_revision_detected_handler' in cm_global.variables:
            for k, f in cm_global.variables['cm.on_revision_detected_handler']:
                try:
                    f(core.comfy_ui_revision)
                except Exception:
                    logging.error(f"[ERROR] '{k}' on_revision_detected_handler")
                    traceback.print_exc()

            del cm_global.variables['cm.on_revision_detected_handler']
        else:
            logging.warning("[ComfyUI-Manager] Some features are restricted due to your ComfyUI being outdated.")
        # <--

        if current_branch == "master":
            if comfyui_tag:
                logging.info(f"### ComfyUI Version: {comfyui_tag} | Released on '{core.comfy_ui_commit_datetime.date()}'")
            else:
                logging.info(f"### ComfyUI Revision: {core.comfy_ui_revision} [{comfy_ui_hash[:8]}] | Released on '{core.comfy_ui_commit_datetime.date()}'")
        else:
            if comfyui_tag:
                logging.info(f"### ComfyUI Version: {comfyui_tag} on '{current_branch}' | Released on '{core.comfy_ui_commit_datetime.date()}'")
            else:
                logging.info(f"### ComfyUI Revision: {core.comfy_ui_revision} on '{current_branch}' [{comfy_ui_hash[:8]}] | Released on '{core.comfy_ui_commit_datetime.date()}'")
    except Exception:
        if is_detached:
            logging.info(f"### ComfyUI Revision: {core.comfy_ui_revision} [{comfy_ui_hash[:8]}] *DETACHED | Released on '{core.comfy_ui_commit_datetime.date()}'")
        else:
            logging.info("### ComfyUI Revision: UNKNOWN (The currently installed ComfyUI is not a Git repository)")


print_comfyui_version()


def setup_environment():
    git_exe = core.get_config()['git_exe']

    if git_exe != '':
        setup_git_environment(git_exe)


setup_environment()

# Expand Server api

from aiohttp import web
import aiohttp
import json
import zipfile
import urllib.request


def get_model_dir(data, show_log=False):
    if 'download_model_base' in folder_paths.folder_names_and_paths:
        models_base = folder_paths.folder_names_and_paths['download_model_base'][0][0]
    else:
        models_base = folder_paths.models_dir

    # NOTE: Validate to prevent path traversal.
    if any(char in data['filename'] for char in {'/', '\\', ':'}):
        return None

    def resolve_custom_node(save_path):
        save_path = save_path[13:] # remove 'custom_nodes/'

        # NOTE: Validate to prevent path traversal.
        if save_path.startswith(os.path.sep) or ':' in save_path:
            return None

        repo_name = save_path.replace('\\','/').split('/')[0] # get custom node repo name

        # NOTE: The creation of files within the custom node path should be removed in the future.
        repo_path = core.lookup_installed_custom_nodes_legacy(repo_name)
        if repo_path is not None and repo_path[0]:
            # Returns the retargeted path based on the actually installed repository
            return os.path.join(os.path.dirname(repo_path[1]), save_path)
        else:
            return None

    if data['save_path'] != 'default':
        if '..' in data['save_path'] or data['save_path'].startswith('/'):
            if show_log:
                logging.info(f"[WARN] '{data['save_path']}' is not allowed path. So it will be saved into 'models/etc'.")
            base_model = os.path.join(models_base, "etc")
        else:
            if data['save_path'].startswith("custom_nodes"):
                base_model = resolve_custom_node(data['save_path'])
                if base_model is None:
                    if show_log:
                        logging.info(f"[ComfyUI-Manager] The target nodepack for model download is not installed: {data['save_path']}")
                    return None
            else:
                base_model = os.path.join(models_base, data['save_path'])
    else:
        model_dir_name = model_dir_name_map.get(data['type'].lower())
        if model_dir_name is not None:
            base_model = folder_paths.folder_names_and_paths[model_dir_name][0][0]
        else:
            base_model = os.path.join(models_base, "etc")

    return base_model


def get_model_path(data, show_log=False):
    base_model = get_model_dir(data, show_log)
    if base_model is None:
        return None
    else:
        if data['filename'] == '<huggingface>':
            return os.path.join(base_model, os.path.basename(data['url']))
        else:
            return os.path.join(base_model, data['filename'])


def nickname_filter(json_obj):
    preemptions_map = {}

    for k, x in json_obj.items():
        if 'preemptions' in x[1]:
            for y in x[1]['preemptions']:
                preemptions_map[y] = k
        elif k.endswith("/ComfyUI"):
            for y in x[0]:
                preemptions_map[y] = k

    updates = {}
    for k, x in json_obj.items():
        removes = set()
        for y in x[0]:
            k2 = preemptions_map.get(y)
            if k2 is not None and k != k2:
                removes.add(y)

        if len(removes) > 0:
            updates[k] = [y for y in x[0] if y not in removes]

    for k, v in updates.items():
        json_obj[k][0] = v

    return json_obj


class TaskBatch:
    def __init__(self, batch_json, tasks, failed):
        self.nodepack_result = {}
        self.canceled = {}
        self.model_result = {}
        self.batch_id = batch_json.get('batch_id') if batch_json is not None else None
        self.batch_json = batch_json
        self.tasks = tasks
        self.current_index = 0
        self.stats = {}
        self.failed = failed if failed is not None else set()
        self.is_aborted = False

    def is_done(self):
        return len(self.tasks) <= self.current_index

    def get_next(self):
        if self.is_done():
            return None

        item = self.tasks[self.current_index]
        self.current_index += 1
        return item

    def done_count(self):
        return len(self.nodepack_result) + len(self.model_result)

    def total_count(self):
        return len(self.tasks)

    def abort(self):
        self.is_aborted = True

    def finalize(self):
        if self.batch_id is not None:
            batch_path = os.path.join(context.manager_batch_history_path, self.batch_id+".json")
            json_obj = {
                "batch": self.batch_json,
                "nodepack_result": self.nodepack_result,
                "model_result": self.model_result,
                "failed": list(self.failed)
            }
            with open(batch_path, "w") as json_file:
                json.dump(json_obj, json_file, indent=4)


temp_queue_batch = []
task_batch_queue = deque()
tasks_in_progress = set()
task_worker_lock = threading.Lock()
update_check_done = threading.Event()
update_check_done.set()
update_check_lock = threading.Lock()
update_check_paths = {}
update_check_ui_ids = set()
aborted_batch = None


def finalize_temp_queue_batch(batch_json=None, failed=None):
    """
    make temp_queue_batch as a batch snapshot and add to batch_queue
    """

    global temp_queue_batch

    if len(temp_queue_batch):
        batch = TaskBatch(batch_json, temp_queue_batch, failed)
        task_batch_queue.append(batch)
        temp_queue_batch = []


def reservation_key(node_name, is_unknown):
    return node_name if is_unknown else node_name.lower()


def replaces_cnr_with_nightly(node_id, outcome):
    return isinstance(outcome, reserved_actions.Plan) and outcome.params['version'] == 'nightly' and core.unified_manager.is_enabled(node_id, 'cnr')


def schedule_allowed(kind, params):
    if kind in ('disable', 'update-comfyui'):
        return True
    if kind == 'switch-comfyui':
        return is_allowed_security_level('high+')
    if 'url' in params:
        return _dedicated_install_allowed('allow_git_url_install')
    return is_allowed_security_level('middle')


def is_install_allowed(version_spec):
    # Check the resolved target, including requests with misleading metadata.
    level = 'middle+' if version_spec in ('nightly', 'unknown') else 'middle'
    if not is_allowed_security_level(level):
        logging.error(SECURITY_MESSAGE_MIDDLE_P if level == 'middle+' else SECURITY_MESSAGE_MIDDLE)
        return False
    return True


async def task_worker():
    global task_queue
    global tasks_in_progress

    await core.unified_manager.reload('cache')

    canceled_by_the_task = {}

    def queue_result(key, outcome, from_update_all=False):
        if not from_update_all and not isinstance(outcome, reserved_actions.Plan):
            core.take_back_put_off_deletion(outcome)
        change = reserved_actions.request(key, outcome, keep_scheduled=from_update_all)
        if 'canceled' in change:
            canceled_by_the_task['kind'] = change['canceled']
        return 'success' if 'scheduled' in change else 'skip'

    async def do_install(item, operation) -> str:
        ui_id, node_spec_str, channel, mode, skip_post_install, nightly_url = item

        try:
            node_spec = core.unified_manager.resolve_node_spec(node_spec_str)
            if node_spec is None:
                logging.error(f"Cannot resolve install target: '{node_spec_str}'")
                return f"Cannot resolve install target: '{node_spec_str}'"

            node_name, version_spec, is_specified = node_spec
            if not is_install_allowed(version_spec):
                return 'Installation blocked by security policy'
            if operation == 'reinstall':
                outcome = await core.unified_manager.check_reinstall(node_name, version_spec, channel, mode, repo_url=nightly_url)
            else:
                outcome = await core.unified_manager.check_install(node_name, version_spec, channel, mode, repo_url=nightly_url, skip_post_install=bool(skip_post_install))
            if not outcome.result:
                logging.error(f"[ComfyUI-Manager] Installation failed:\n{outcome.msg}")
                return outcome.msg

            return queue_result(reservation_key(node_name, version_spec == 'unknown'), outcome)
        except Exception:
            traceback.print_exc()
            return f"Installation failed:\n{node_spec_str}"

    async def do_enable(item) -> str:
        ui_id, cnr_id = item
        version = core.unified_manager.resolve_unspecified_version(cnr_id, guess_mode='inactive') or core.unified_manager.resolve_unspecified_version(cnr_id, guess_mode='active')
        outcome = core.unified_manager.check_enable(cnr_id)
        if replaces_cnr_with_nightly(cnr_id, outcome) and not is_allowed_security_level('middle+'):
            logging.error(SECURITY_MESSAGE_MIDDLE_P)
            return 'failed'
        if outcome.result:
            return queue_result(reservation_key(cnr_id, version == 'unknown'), outcome)

        logging.error(f"[ComfyUI-Manager] Failed to enable '{cnr_id}': {outcome.msg}")
        return f"Failed to enable: '{cnr_id}'"

    async def do_update(item, from_update_all=False):
        ui_id, node_name, node_ver = item

        try:
            if node_ver is None:
                node_ver = core.unified_manager.resolve_unspecified_version(node_name, guess_mode='active')
            is_unknown = node_ver == 'unknown'
            res = core.unified_manager.check_update(node_name, node_ver)

            if is_unknown:
                # unknown_active_nodes[node_id] = (url, fullpath) — url can be
                # None when git_utils.git_url() in manager_core can't determine
                # the remote URL. Downstream branches at L504/507 already
                # handle url is None, so we just need a None-safe title.
                url = core.unified_manager.unknown_active_nodes.get(node_name, (None,))[0]
                title = core.unknown_node_id(url) if url else node_name
            else:
                url = core.unified_manager.cnr_map[node_name].get('repository')
                title = core.unified_manager.cnr_map[node_name]['name']

            if url is not None:
                base_res = {'url': url, 'title': title}
            else:
                base_res = {'title': title}

            if res.result:
                base_res['msg'] = queue_result(reservation_key(node_name, is_unknown), res, from_update_all=from_update_all)
                return base_res

            base_res['msg'] = res.msg or f"An error occurred while updating '{node_name}'."
            logging.error(f"\nERROR: An error occurred while updating '{node_name}': {res.msg} (res.result={res.result}, res.action={res.action})")
            return base_res
        except Exception:
            traceback.print_exc()

        return {'msg':f"An error occurred while updating '{node_name}'."}

    async def do_update_comfyui(is_stable) -> str:
        try:
            outcome = core.check_update_comfyui(is_stable)
            if not outcome.result:
                logging.error(f"[ComfyUI-Manager] {outcome.msg}")
                return outcome.msg

            return queue_result(reserved_actions.COMFYUI_KEY, outcome)
        except Exception as e:
            traceback.print_exc()
            return core.failure_reason(e)

    async def do_fix(item) -> str:
        # Align check level with SECURITY_MESSAGE_HIGH_P (which names "high+"),
        # matching the parallel update in comfyui_manager/glob/manager_server.py
        # do_fix. Prior combo of `'high' + HIGH_P` logged a stricter-sounding
        # message than the gate actually enforced.
        if not is_allowed_security_level('high+'):
            logging.error(SECURITY_MESSAGE_HIGH_P)
            return 'failed'

        ui_id, node_name, node_ver = item

        try:
            res = core.unified_manager.check_fix(node_name, node_ver)

            if res.result:
                return queue_result(reservation_key(node_name, node_ver == 'unknown'), res)
            else:
                logging.error(res.msg)

            logging.error(f"\nERROR: An error occurred while fixing '{node_name}@{node_ver}'.")
        except Exception:
            traceback.print_exc()

        return f"An error occurred while fixing '{node_name}@{node_ver}'."

    async def do_uninstall(item) -> str:
        ui_id, node_name, is_unknown = item

        try:
            res = core.unified_manager.check_uninstall(node_name, is_unknown)

            if res.result:
                return queue_result(reservation_key(node_name, is_unknown), res)

            logging.error(f"\nERROR: An error occurred while uninstalling '{node_name}'.\n{res.msg}")
        except Exception:
            traceback.print_exc()

        return f"An error occurred while uninstalling '{node_name}'."

    async def do_disable(item) -> str:
        ui_id, node_name, is_unknown = item

        try:
            res = core.unified_manager.check_disable(node_name, is_unknown)

            if res.result:
                return queue_result(reservation_key(node_name, is_unknown), res)

            logging.error(f"[ComfyUI-Manager] Failed to disable '{node_name}': {res.msg}")
        except Exception:
            traceback.print_exc()

        return f"Failed to disable: '{node_name}'"

    async def do_install_model(item) -> str:
        ui_id, json_data = item

        model_path = get_model_path(json_data)
        model_url = json_data['url']

        try:
            if model_path is not None:
                logging.info(f"Install model '{json_data['name']}' from '{model_url}' into '{model_path}'")

                if json_data['filename'] == '<huggingface>':
                    if os.path.exists(os.path.join(model_path, os.path.dirname(json_data['url']))):
                        logging.error(f"[ComfyUI-Manager] the model path already exists: {model_path}")
                        return f"The model path already exists: {model_path}"

                    logging.info(f"[ComfyUI-Manager] Downloading '{model_url}' into '{model_path}'")
                    manager_downloader.download_repo_in_bytes(repo_id=model_url, local_dir=model_path)

                    return 'success'

                elif not core.get_config()['model_download_by_agent'] and (
                        model_url.startswith('https://github.com') or model_url.startswith('https://huggingface.co') or model_url.startswith('https://heibox.uni-heidelberg.de')):
                    model_dir = get_model_dir(json_data, True)
                    download_url(model_url, model_dir, filename=json_data['filename'])
                else:
                    download_url_with_agent(model_url, model_path)

                if model_path.endswith('.zip'):
                    core.unzip(model_path)

                return 'success'
            else:
                logging.error(f"[ComfyUI-Manager] Model installation error: invalid model type - {json_data['type']}")
                return f"Invalid model type: {json_data['type']}"

        except Exception as e:
            traceback.print_exc()
            logging.error(f"[ComfyUI-Manager] Model installation error: {model_url}")
            return core.failure_reason(e, urls=(model_url, manager_downloader.HF_ENDPOINT))

    while True:
        with task_worker_lock:
            if len(task_batch_queue) > 0:
                cur_batch = task_batch_queue[0]
            else:
                logging.info("\n[ComfyUI-Manager] All tasks are completed.")
                logging.info("\nAfter restarting ComfyUI, please refresh the browser.")

                res = {'status': 'all-done'}

                PromptServer.instance.send_sync("cm-queue-status", res)

                return

        if cur_batch.is_done():
            logging.info(f"\n[ComfyUI-Manager] A tasks batch(batch_id={cur_batch.batch_id}) is completed.\nstat={cur_batch.stats}")

            res = {'status': 'batch-done',
                   'nodepack_result': cur_batch.nodepack_result,
                   'model_result': cur_batch.model_result,
                   'canceled': cur_batch.canceled,
                   'restart_required': bool(reserved_actions.view()),
                   'total_count': cur_batch.total_count(),
                   'done_count': cur_batch.done_count(),
                   'batch_id': cur_batch.batch_id,
                   'remaining_batch_count': len(task_batch_queue) }

            PromptServer.instance.send_sync("cm-queue-status", res)
            cur_batch.finalize()
            task_batch_queue.popleft()
            continue

        with task_worker_lock:
            kind, item = cur_batch.get_next()
            tasks_in_progress.add((kind, item[0]))

        # a check fetches the repositories of the nodepacks, which a model download and an update of ComfyUI do not touch
        if kind not in ('install-model', 'update-comfyui'):
            update_check_done.wait()

        try:
            if kind in ('install', 'reinstall'):
                msg = await do_install(item, kind)
            elif kind == 'enable':
                msg = await do_enable(item)
            elif kind == 'install-model':
                msg = await do_install_model(item)
            elif kind == 'update':
                msg = await do_update(item)
            elif kind == 'update-main':
                msg = await do_update(item, from_update_all=True)
            elif kind == 'update-comfyui':
                msg = await do_update_comfyui(item[1])
            elif kind == 'fix':
                msg = await do_fix(item)
            elif kind == 'uninstall':
                msg = await do_uninstall(item)
            elif kind == 'disable':
                msg = await do_disable(item)
            else:
                msg = "Unexpected kind: " + kind
        except Exception:
            traceback.print_exc()
            msg = f"Exception: {(kind, item)}"

        with task_worker_lock:
            tasks_in_progress.remove((kind, item[0]))

        ui_id = item[0]
        if 'kind' in canceled_by_the_task:
            cur_batch.canceled[ui_id] = canceled_by_the_task.pop('kind')
        if kind == 'install-model':
            cur_batch.model_result[ui_id] = msg
            ui_target = "model_manager"
        elif kind == 'update-main':
            cur_batch.nodepack_result[ui_id] = msg
            ui_target = "main"
        elif kind == 'update-comfyui':
            cur_batch.nodepack_result['comfyui'] = msg
            ui_target = "main"
        elif kind == 'update':
            cur_batch.nodepack_result[ui_id] = msg['msg']
            ui_target = "nodepack_manager"
        else:
            cur_batch.nodepack_result[ui_id] = msg
            ui_target = "nodepack_manager"

        if kind in ('install', 'reinstall'):
            node_name, _, version = item[1].partition('@')
            restart_required = reservation_key(node_name, version == 'unknown') in reserved_actions.view()
        elif kind == 'update-comfyui':
            restart_required = reserved_actions.COMFYUI_KEY in reserved_actions.view()
        elif kind == 'install-model':
            restart_required = False
        else:
            restart_required = reservation_key(item[1], len(item) > 2 and item[2] in (True, 'unknown')) in reserved_actions.view()
        cur_batch.stats[kind] = cur_batch.stats.get(kind, 0) + 1

        PromptServer.instance.send_sync("cm-queue-status",
                                        {'status': 'in_progress',
                                         'target': item[0],
                                         'batch_id': cur_batch.batch_id,
                                         'ui_target': ui_target,
                                         'restart_required': restart_required,
                                         'total_count': cur_batch.total_count(),
                                         'done_count': cur_batch.done_count()})


class Refusal(web.Response):
    def __init__(self, setting, status=403):
        super().__init__(status=status, text="A security error has occurred. Please check the terminal logs")
        self.setting = setting


@routes.post("/v2/manager/queue/batch")
async def queue_batch(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    json_data = await request.json()

    batch_id = json_data.get('batch_id')
    if batch_id is not None:
        if not isinstance(batch_id, str) or manager_security.get_safe_file_path(batch_id, context.manager_batch_history_path) is None:
            logging.warning(f"[Security] Invalid batch id rejected: {batch_id}")
            return web.Response(text="Invalid batch id", status=400)

    failed = set()
    reasons = {}

    def refuse(x, res):
        failed.add(x['id'])
        reasons[x['id']] = {'reason': res.setting} if isinstance(res, Refusal) else {'text': res.text}

    for k, v in json_data.items():
        if k == 'update_all':
            await _update_all({'mode': v})

        elif k in ('install', 'reinstall'):
            for x in v:
                res = await _queue_node_install(x, k)
                if res.status != 200:
                    refuse(x, res)

        elif k == 'uninstall':
            for x in v:
                res = await _uninstall_custom_node(x)
                if res.status != 200:
                    refuse(x, res)

        elif k == 'update':
            for x in v:
                res = await _update_custom_node(x)
                if res.status != 200:
                    refuse(x, res)

        elif k == 'update_comfyui':
            if v:
                _update_comfyui()

        elif k == 'disable':
            for x in v:
                await _disable_node(x)

        elif k == 'install_model':
            for x in v:
                res = await _install_model(x)
                if res.status != 200:
                    refuse(x, res)

        elif k == 'fix':
            for x in v:
                res = await _fix_custom_node(x)
                if res.status != 200:
                    refuse(x, res)

    with task_worker_lock:
        finalize_temp_queue_batch(json_data, failed)
        _queue_start()

    return web.json_response({"failed": list(failed), "reasons": reasons}, content_type='application/json')


@routes.get("/v2/manager/reserved")
async def get_reserved(request):
    applied_at, results, unreadable = reserved_actions.last_apply()
    return web.json_response({'reserved': reserved_actions.view(), 'last_result': results, 'last_applied_at': applied_at, 'last_unreadable': unreadable})


@routes.post("/v2/manager/reserved/cancel")
async def cancel_reserved(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    try:
        key = (await request.json())['id']
    except (KeyError, TypeError, ValueError):
        key = None
    if not isinstance(key, str):
        return web.Response(status=400, text="Invalid request body: expected JSON object with an 'id' field")

    action = reserved_actions.scheduled(key)
    if action is None:
        return web.Response(status=404, text=f"No action is scheduled for '{key}'")

    if not (is_allowed_security_level('middle') or schedule_allowed(action['kind'], action['params'])):
        logging.error(SECURITY_MESSAGE_MIDDLE)
        return web.Response(status=403, text="A security error has occurred. Please check the terminal logs")

    if not reserved_actions.cancel(key, action):
        return web.Response(status=409, text=f"The action scheduled for '{key}' changed while it was canceled. Look at it again.")

    return web.json_response({'reserved': reserved_actions.view()})


@routes.get("/v2/manager/queue/history_list")
async def get_history_list(request):
    history_path = context.manager_batch_history_path

    try:
        files = [os.path.join(history_path, f) for f in os.listdir(history_path) if os.path.isfile(os.path.join(history_path, f))]
        files.sort(key=lambda x: os.path.getmtime(x), reverse=True)
        history_ids = [os.path.basename(f)[:-5] for f in files]

        return web.json_response({"ids": list(history_ids)}, content_type='application/json')
    except Exception as e:
        logging.error(f"[ComfyUI-Manager] /v2/manager/queue/history_list - {e}")
        return web.Response(status=400)


@routes.get("/v2/manager/queue/history")
async def get_history(request):
    try:
        history_id = request.rel_url.query["id"]

        # Prevent path traversal attacks
        batch_path = manager_security.get_safe_file_path(history_id, context.manager_batch_history_path)
        if batch_path is None:
            logging.warning(f"[Security] Invalid history id rejected: {history_id}")
            return web.Response(text="Invalid history id", status=400)

        with open(batch_path, 'r', encoding='utf-8') as file:
            json_str = file.read()
            json_obj = json.loads(json_str)
            return web.json_response(json_obj, content_type='application/json')

    except Exception as e:
        logging.error(f"[ComfyUI-Manager] /v2/manager/queue/history - {e}")

    return web.Response(status=400)


@routes.get("/v2/customnode/getmappings")
async def fetch_customnode_mappings(request):
    """
    provide unified (node -> nodepack) mapping list
    """
    mode = request.rel_url.query.get("mode", "cache")

    nickname_mode = False
    if mode == "nickname":
        mode = "local"
        nickname_mode = True

    json_obj = await core.get_data_by_mode(mode, 'extension-node-map.json')
    json_obj = core.map_to_unified_keys(json_obj)

    if nickname_mode:
        json_obj = nickname_filter(json_obj)

    all_nodes = set()
    patterns = []
    for k, x in json_obj.items():
        all_nodes.update(set(x[0]))

        if 'nodename_pattern' in x[1]:
            patterns.append((x[1]['nodename_pattern'], x[0]))

    missing_nodes = set(nodes.NODE_CLASS_MAPPINGS.keys()) - all_nodes

    for x in missing_nodes:
        for pat, item in patterns:
            if re.match(pat, x):
                item.append(x)

    return web.json_response(json_obj, content_type='application/json')


@routes.get("/v2/customnode/fetch_updates")
async def fetch_updates(request):
    return web.json_response(
        {
            "error": "This endpoint has been deprecated",
            "message": "Repository fetching is no longer supported. Please ask for a check with /v2/customnode/check_update.",
            "deprecated": True,
        },
        status=410,
    )


@routes.post("/v2/manager/queue/update_all")
async def update_all(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection
    json_data = dict(request.rel_url.query)
    return await _update_all(json_data)


async def _update_all(json_data):
    if not is_allowed_security_level('middle+'):
        logging.error(SECURITY_MESSAGE_MIDDLE_P)
        return web.Response(status=403)

    with task_worker_lock:
        is_processing = task_worker_thread is not None and task_worker_thread.is_alive()
        if is_processing:
            return web.Response(status=401)
        
    await core.save_snapshot_with_postfix('autosave')

    if json_data["mode"] == "local":
        channel = 'local'
    else:
        channel = core.get_config()['channel_url']

    await core.unified_manager.reload(json_data["mode"])
    await core.unified_manager.get_custom_nodes(channel, json_data["mode"])

    reserved = reserved_actions.view()
    put_off = core.put_off_deletions()
    for k, v in core.unified_manager.active_nodes.items():
        if k == 'comfyui-manager':
            # skip updating comfyui-manager if desktop version
            if os.environ.get('__COMFYUI_DESKTOP_VERSION__'):
                continue

        if reservation_key(k, False) in reserved or core.folder_key(v[1]) in put_off:
            continue

        update_item = k, k, v[0]
        temp_queue_batch.append(("update-main", update_item))

    for k, v in core.unified_manager.unknown_active_nodes.items():
        if k == 'comfyui-manager':
            # skip updating comfyui-manager if desktop version
            if os.environ.get('__COMFYUI_DESKTOP_VERSION__'):
                continue

        if v[1] in core.unified_manager.invalid_installations or reservation_key(k, True) in reserved or core.folder_key(v[1]) in put_off:
            continue

        update_item = k, k, 'unknown'
        temp_queue_batch.append(("update-main", update_item))

    return web.Response(status=200)


def convert_markdown_to_html(input_text):
    """Parse source markdown, escaping text and URLs at their HTML boundaries."""
    pattern_a = re.compile(r'\[a/([^]]+)]\(([^)]+)\)')
    pattern_w = re.compile(r'\[w/([^]]+)]')
    pattern_i = re.compile(r'\[i/([^]]+)]')
    pattern_bold = re.compile(r'\*\*([^*]+)\*\*')
    pattern_white = re.compile(r'%%([^*]+)%%')

    # Format link labels separately from URLs; escape URLs when inserted.
    hrefs = []

    def replace_a(match):
        # Entities written in the source URL (e.g. &amp;) retain their meaning.
        url = html_utils.unescape_html_entities(match.group(2))
        hrefs.append(html_utils.sanitize_url(url))
        text = html_utils.escape_html_text(match.group(1))
        return f"<a href='\x00H{len(hrefs) - 1}\x00' target='_blank' rel='noopener noreferrer'>{text}</a>"

    def replace_w(match):
        return f"<p class='cm-warn-note'>{match.group(1)}</p>"

    def replace_i(match):
        return f"<p class='cm-info-note'>{match.group(1)}</p>"

    def replace_bold(match):
        return f"<B>{match.group(1)}</B>"

    def replace_white(match):
        return f"<font color='white'>{match.group(1)}</font>"

    # NUL dropped first so the input cannot forge the href placeholders.
    input_text = input_text.replace('\x00', '')
    input_text = input_text.replace('\\[', '&#91;').replace('\\]', '&#93;')

    # Parse links before escaping prose, so generated text entities never enter URLs.
    parts = []
    start = 0
    for match in pattern_a.finditer(input_text):
        parts.append(manager_util.sanitize_tag(input_text[start:match.start()]))
        parts.append(replace_a(match))
        start = match.end()
    parts.append(manager_util.sanitize_tag(input_text[start:]))
    result_text = ''.join(parts)
    result_text = re.sub(pattern_w, replace_w, result_text)
    result_text = re.sub(pattern_i, replace_i, result_text)
    result_text = re.sub(pattern_bold, replace_bold, result_text)
    result_text = re.sub(pattern_white, replace_white, result_text)
    result_text = result_text.replace("\n", "<BR>")

    return re.sub(
        r'\x00H(\d+)\x00',
        lambda m: html_utils.escape_html_attribute(hrefs[int(m.group(1))]),
        result_text,
    )


def populate_markdown(x):
    if 'description' in x:
        x['description'] = convert_markdown_to_html(x['description'])

    if 'name' in x:
        x['name'] = manager_util.sanitize_tag(x['name'])

    if 'title' in x:
        x['title'] = manager_util.sanitize_tag(x['title'])


@routes.get("/v2/manager/is_legacy_manager_ui")
async def is_legacy_manager_ui(request):
    return web.json_response(
        {"is_legacy_manager_ui": args.enable_manager_legacy_ui},
        content_type="application/json",
        status=200,
    )


# freeze imported version
startup_time_installed_node_packs = core.get_installed_node_packs()
@routes.get("/v2/customnode/installed")
async def installed_list(request):
    mode = request.query.get('mode', 'default')

    if mode == 'imported':
        res = startup_time_installed_node_packs
    else:
        res = core.get_installed_node_packs()

    return web.json_response(res, content_type='application/json')


@routes.post("/v2/customnode/check_update")
async def check_update(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    json_data = await request.json()
    mode = json_data["mode"]
    ui_id = json_data["ui_id"]

    if mode == "local":
        channel = 'local'
    else:
        channel = core.get_config()['channel_url']

    paths = {}
    for k, v in (await core.get_unified_total_nodes(channel, mode, 'cache')).items():
        if v.get('active_version') == 'unknown':
            path = core.unified_manager.unknown_active_nodes[k][1]
        elif v.get('active_version') == 'nightly':
            path = core.unified_manager.active_nodes[k][1]
        else:
            continue

        if path not in core.unified_manager.invalid_installations:
            paths[k] = path

    def check():
        fetched = 0
        updatable = []

        def on_fetched(done_count):
            PromptServer.instance.send_sync("cm-check-update",
                                            {'status': 'in_progress', 'done_count': fetched + done_count, 'total_count': len(update_check_paths)})

        while True:
            with update_check_lock:
                added = dict(list(update_check_paths.items())[fetched:])
                if updatable is None or not added:
                    # under the lock: a request is added to this check, or starts the next one
                    ui_ids = list(update_check_ui_ids)
                    update_check_done.set()
                    break

            try:
                updatable += core.fetch_git_node_packs(added, on_fetched)
                fetched += len(added)
            except Exception:
                # the pages that wait are told that the check failed
                traceback.print_exc()
                updatable = None

        PromptServer.instance.send_sync("cm-check-update", {'status': 'done', 'updatable': updatable, 'ui_ids': ui_ids})

    # a check that runs fetches these too, and its result names the requests that it answers
    with update_check_lock:
        if update_check_done.is_set():
            threading.Thread(target=check).start()
            update_check_done.clear()
            update_check_paths.clear()
            update_check_ui_ids.clear()

        update_check_paths.update(paths)
        update_check_ui_ids.add(ui_id)

    return web.json_response({})


@routes.get("/v2/customnode/getlist")
async def fetch_customnode_list(request):
    """
    provide unified custom node list
    """
    mode = request.rel_url.query.get("mode", "cache")

    if mode == "local":
        channel = 'local'
    else:
        channel = core.get_config()['channel_url']

    try:
        node_packs = await core.get_unified_total_nodes(channel, mode, 'cache')
    except core.InvalidChannel as e:
        logging.warning(f"[ComfyUI-Manager] {e.reason}")
        return web.Response(status=403, text=e.reason)
    json_obj_github = core.get_data_by_mode(mode, 'github-stats.json', 'default')
    json_obj_extras = core.get_data_by_mode(mode, 'extras.json', 'default')

    core.populate_github_stats(node_packs, await json_obj_github)
    core.populate_favorites(node_packs, await json_obj_extras)

    reserved = reserved_actions.view()
    for k, v in node_packs.items():
        populate_markdown(v)
        key = reservation_key(k, v.get('version') == 'unknown')
        if key in reserved:
            v['reserved'] = reserved[key]

    if 'comfyui-manager' in node_packs:
        del node_packs['comfyui-manager']

    if 'https://github.com/ltdrdata/ComfyUI-Manager' in node_packs:
        del node_packs['https://github.com/ltdrdata/ComfyUI-Manager']
        
    if 'https://github.com/Comfy-Org/ComfyUI-Manager' in node_packs:
        del node_packs['https://github.com/Comfy-Org/ComfyUI-Manager']

    if channel != 'local':
        found = 'custom'

        if channel == core.DEFAULT_CHANNEL:
            channel = 'default'
        else:
            for name, url in core.get_channel_dict().items():
                if url == channel:
                    found = name
                    break

            channel = found

    result = dict(channel=channel, node_packs=node_packs.to_dict())

    return web.json_response(result, content_type='application/json')


def check_model_installed(json_obj):
    def is_exists(model_dir_name, filename, url):
        if filename == '<huggingface>':
            filename = os.path.basename(url)

        dirs = folder_paths.get_folder_paths(model_dir_name)

        for x in dirs:
            if os.path.exists(os.path.join(x, filename)):
                return True

        return False

    model_dir_names = ['checkpoints', 'loras', 'vae', 'text_encoders', 'diffusion_models', 'clip_vision', 'embeddings',
                       'diffusers', 'vae_approx', 'controlnet', 'gligen', 'upscale_models', 'hypernetworks',
                       'photomaker', 'classifiers']

    total_models_files = set()
    for x in model_dir_names:
        for y in folder_paths.get_filename_list(x):
            total_models_files.add(y)

    def process_model_phase(item):
        if 'diffusion' not in item['filename'] and 'pytorch' not in item['filename'] and 'model' not in item['filename']:
            # non-general name case
            if item['filename'] in total_models_files:
                item['installed'] = 'True'
                return

        if item['save_path'] == 'default':
            model_dir_name = model_dir_name_map.get(item['type'].lower())
            if model_dir_name is not None:
                item['installed'] = str(is_exists(model_dir_name, item['filename'], item['url']))
            else:
                item['installed'] = 'False'
        else:
            model_dir_name = item['save_path'].split('/')[0]
            if model_dir_name in folder_paths.folder_names_and_paths:
                if is_exists(model_dir_name, item['filename'], item['url']):
                    item['installed'] = 'True'

            if 'installed' not in item:
                if item['filename'] == '<huggingface>':
                    filename = os.path.basename(item['url'])
                else:
                    filename = item['filename']

                fullpath = os.path.join(folder_paths.models_dir, item['save_path'], filename)
                subpath = os.path.join(item['save_path'].partition('/')[2], filename)
                found = os.path.exists(fullpath) or folder_paths.get_full_path(model_dir_name, subpath)

                item['installed'] = 'True' if found else 'False'

    with concurrent.futures.ThreadPoolExecutor(8) as executor:
        for item in json_obj['models']:
            executor.submit(process_model_phase, item)


@routes.get("/v2/externalmodel/getlist")
async def fetch_externalmodel_list(request):
    # The model list is only allowed in the default channel, yet.
    json_obj = await core.get_data_by_mode(request.rel_url.query.get("mode", "cache"), 'model-list.json')

    check_model_installed(json_obj)

    for x in json_obj['models']:
        populate_markdown(x)

    return web.json_response(json_obj, content_type='application/json')


@PromptServer.instance.routes.get("/v2/snapshot/getlist")
async def get_snapshot_list(request):
    items = [f[:-5] for f in os.listdir(context.manager_snapshot_path) if f.endswith('.json')]
    items.sort(reverse=True)
    return web.json_response({'items': items}, content_type='application/json')


@routes.post("/v2/snapshot/remove")
async def remove_snapshot(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection
    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE)
        return web.json_response({'reason': 'security_level'}, status=403)

    try:
        target = request.rel_url.query["target"]

        # Prevent path traversal attacks
        path = manager_security.get_safe_file_path(target, context.manager_snapshot_path)
        if path is None:
            logging.warning(f"[Security] Invalid snapshot target rejected: {target}")
            return web.Response(text="Invalid target", status=400)

        if os.path.exists(path):
            os.remove(path)

        return web.Response(status=200)
    except KeyError:
        return web.Response(status=400, text="Missing 'target' query parameter")
    except OSError as e:
        logging.error(f"[ComfyUI-Manager] Failed to remove the snapshot: {e}")
        return web.Response(status=400, text=e.strerror)


@routes.post("/v2/snapshot/restore")
async def restore_snapshot(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection
    if not is_allowed_security_level('high+'):
        logging.error(SECURITY_MESSAGE_HIGH_P)
        return web.json_response({'reason': 'security_level'}, status=403)

    try:
        target = request.rel_url.query["target"]

        # Prevent path traversal attacks
        path = manager_security.get_safe_file_path(target, context.manager_snapshot_path)
        if path is None:
            logging.warning(f"[Security] Invalid snapshot target rejected: {target}")
            return web.Response(text="Invalid target", status=400)

        if os.path.exists(path):
            if not os.path.exists(context.manager_startup_script_path):
                os.makedirs(context.manager_startup_script_path)

            target_path = os.path.join(context.manager_startup_script_path, "restore-snapshot.json")
            shutil.copy(path, target_path)

            logging.info(f"Snapshot restore scheduled: `{target}`")
            return web.Response(status=200)

        logging.error(f"Snapshot file not found: `{path}`")
        return web.Response(status=400, text="Snapshot file not found")
    except KeyError:
        return web.Response(status=400, text="Missing 'target' query parameter")
    except OSError as e:
        logging.error(f"[ComfyUI-Manager] Failed to restore the snapshot: {e}")
        return web.Response(status=400, text=e.strerror)


@routes.get("/v2/snapshot/get_current")
async def get_current_snapshot_api(request):
    try:
        return web.json_response(await core.get_current_snapshot(), content_type='application/json')
    except Exception:
        return web.Response(status=400)


@routes.post("/v2/snapshot/save")
async def save_snapshot(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection
    try:
        await core.save_snapshot_with_postfix('snapshot')
        return web.Response(status=200)
    except OSError as e:
        logging.error(f"[ComfyUI-Manager] Failed to save the snapshot: {e}")
        return web.Response(status=400, text=e.strerror)


def unzip_install(files):
    temp_filename = 'manager-temp.zip'
    for url in files:
        if url.endswith("/"):
            url = url[:-1]
        try:
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/58.0.3029.110 Safari/537.3'}

            req = urllib.request.Request(url, headers=headers)
            response = urllib.request.urlopen(req)
            data = response.read()

            with open(temp_filename, 'wb') as f:
                f.write(data)

            with zipfile.ZipFile(temp_filename, 'r') as zip_ref:
                zip_ref.extractall(core.get_default_custom_nodes_path())

            os.remove(temp_filename)
        except Exception as e:
            logging.error(f"Install(unzip) error: {url} / {e}")
            return False

    logging.info("Installation was successful.")
    return True


@routes.get("/v2/customnode/versions/{node_name}")
async def get_cnr_versions(request):
    node_name = request.match_info.get("node_name", None)
    versions = core.cnr_utils.all_versions_of_node(node_name)

    if versions is not None:
        return web.json_response(versions, content_type='application/json')

    return web.Response(status=400)


@routes.get("/v2/customnode/disabled_versions/{node_name}")
async def get_disabled_versions(request):
    node_name = request.match_info.get("node_name", None)
    versions = []
    if node_name in core.unified_manager.nightly_inactive_nodes:
        versions.append(dict(version='nightly'))

    for v in core.unified_manager.cnr_inactive_nodes.get(node_name, {}).keys():
        versions.append(dict(version=v))

    if versions:
        return web.json_response(versions, content_type='application/json')

    return web.Response(status=400)


@routes.post("/v2/customnode/import_fail_info")
async def import_fail_info(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    json_data = await request.json()

    if 'cnr_id' in json_data:
        module_name = core.unified_manager.get_module_name(json_data['cnr_id'])
    else:
        module_name = core.unified_manager.get_module_name(json_data['url'])

    if module_name is not None:
        info = cm_global.error_dict.get(module_name)
        if info is not None:
            return web.json_response(info)

    return web.Response(status=400)


@routes.post("/v2/customnode/import_fail_info_bulk")
async def import_fail_info_bulk(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    try:
        json_data = await request.json()

        # Basic validation - ensure we have either cnr_ids or urls
        if not isinstance(json_data, dict):
            return web.Response(status=400, text="Request body must be a JSON object")

        if "cnr_ids" not in json_data and "urls" not in json_data:
            return web.Response(
                status=400, text="Either 'cnr_ids' or 'urls' field is required"
            )

        await core.unified_manager.reload('cache')
        await core.unified_manager.get_custom_nodes('default', 'cache')

        results = {}

        if "cnr_ids" in json_data:
            if not isinstance(json_data["cnr_ids"], list):
                return web.Response(status=400, text="'cnr_ids' must be an array")
            for cnr_id in json_data["cnr_ids"]:
                if not isinstance(cnr_id, str):
                    results[cnr_id] = {"error": "cnr_id must be a string"}
                    continue
                module_name = core.unified_manager.get_module_name(cnr_id)
                if module_name is not None:
                    info = cm_global.error_dict.get(module_name)
                    if info is not None:
                        results[cnr_id] = info
                    else:
                        results[cnr_id] = None
                else:
                    results[cnr_id] = None

        if "urls" in json_data:
            if not isinstance(json_data["urls"], list):
                return web.Response(status=400, text="'urls' must be an array")
            for url in json_data["urls"]:
                if not isinstance(url, str):
                    results[url] = {"error": "url must be a string"}
                    continue
                module_name = core.unified_manager.get_module_name(url)
                if module_name is not None:
                    info = cm_global.error_dict.get(module_name)
                    if info is not None:
                        results[url] = info
                    else:
                        results[url] = None
                else:
                    results[url] = None

        return web.json_response(results)
    except Exception as e:
        logging.error(f"[ComfyUI-Manager] Error processing bulk import fail info: {e}")
        return web.Response(status=500, text="Internal server error")


@routes.post("/v2/manager/queue/reset")
async def reset_queue(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection
    global task_batch_queue
    global temp_queue_batch

    with task_worker_lock:
        temp_queue_batch = []
        task_batch_queue = deque()

    return web.Response(status=200)


@routes.get("/v2/manager/queue/status")
async def queue_count(request):
    global task_queue

    with task_worker_lock:
        if len(task_batch_queue) > 0:
            cur_batch = task_batch_queue[0]
            done_count = cur_batch.done_count()
            total_count = cur_batch.total_count()
            in_progress_count = len(tasks_in_progress)
            is_processing = task_worker_thread is not None and task_worker_thread.is_alive()
        else:
            done_count = 0
            total_count = 0
            in_progress_count = 0
            is_processing = False

    return web.json_response({
        'total_count': total_count,
        'done_count': done_count,
        'in_progress_count': in_progress_count,
        'is_processing': is_processing})


def asks_for_an_enable(json_data):
    """Whether an install row asks to enable what is in custom_nodes: it skips the post install, and names no version or a nodepack that is disabled."""
    cnr_id = json_data.get('id')
    selected_version = json_data.get('selected_version')
    if not json_data.get('skip_post_install') or json_data['version'] == 'unknown' or selected_version == 'unknown':
        return False
    return selected_version is None or cnr_id in core.unified_manager.nightly_inactive_nodes or cnr_id in core.unified_manager.cnr_inactive_nodes


async def _queue_node_install(json_data, operation):
    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE)
        return Refusal('security_level')

    cnr_id = json_data.get('id')
    skip_post_install = False if operation == 'reinstall' else json_data.get('skip_post_install')

    if operation != 'reinstall' and asks_for_an_enable(json_data):
        outcome = core.unified_manager.check_enable(cnr_id)
        if not outcome.result:
            return web.Response(status=400, text=outcome.msg)
        enable_item = json_data.get('ui_id'), cnr_id
        temp_queue_batch.append(("enable", enable_item))
        return web.Response(status=200)

    node_spec_str, nightly_url, refusal = await _install_target(json_data)
    if refusal is not None:
        return refusal

    install_item = json_data.get('ui_id'), node_spec_str, json_data['channel'], json_data['mode'], skip_post_install, nightly_url
    temp_queue_batch.append((operation, install_item))

    return web.Response(status=200)


async def _install_target(json_data):
    # CNR versions are checked for flagged status by the install worker.
    risky_level = None
    cnr_id = json_data.get('id')

    git_url = None
    nightly_url = None

    selected_version = json_data.get('selected_version')
    if json_data['version'] != 'unknown' and selected_version != 'unknown':
        if selected_version is None:
            selected_version = 'latest'

        if selected_version != 'nightly':
            risky_level = 'low'
            node_spec_str = f"{cnr_id}@{selected_version}"
        else:
            node_spec_str = f"{cnr_id}@nightly"
            try:
                nightly_url = await core.unified_manager.get_git_install_url(cnr_id, 'nightly', json_data['channel'], json_data['mode'])
                git_url = [nightly_url]
            except (LookupError, core.InvalidChannel):
                logging.error(f"[ComfyUI-Manager] Following nodepack doesn't provide `nightly` version: {cnr_id}")
                return None, None, web.Response(status=404, text=f"Following nodepack doesn't provide `nightly` version: {cnr_id}")

    elif json_data['version'] != 'unknown' and selected_version == 'unknown':
        logging.error(f"[ComfyUI-Manager] Invalid installation request: {json_data}")
        return None, None, web.Response(status=400, text="Invalid installation request")

    else:
        # unknown
        unknown_name = core.unknown_node_id(json_data['files'][0])
        node_spec_str = f"{unknown_name}@unknown"
        git_url = json_data.get('files')

    # apply security policy if not cnr node (nightly isn't regarded as cnr node)
    if risky_level is None:
        if git_url is not None:
            risky_level = await get_risky_level(git_url, json_data.get('pip', []))
        else:
            return None, None, web.Response(status=404, text=f"Following nodepack doesn't provide `nightly` version: ${git_url}")

    if risky_level != 'low' and not is_allowed_security_level('middle+'):
        logging.error(SECURITY_MESSAGE_MIDDLE_P)
        return None, None, Refusal('security_level')

    # Unknown Git installs also require the dedicated flag; preserve the 404 response.
    if risky_level == 'high+':
        if not _dedicated_install_allowed('allow_git_url_install'):
            logging.error(SECURITY_MESSAGE_FLAG_GIT_URL.format(
                listen=args.listen, network_mode=core.get_config()['network_mode']))
            return None, None, Refusal('allow_git_url_install', 404)
    elif not is_allowed_security_level(risky_level):
        logging.error(SECURITY_MESSAGE_GENERAL)
        return None, None, Refusal('security_level', 404)

    return node_spec_str, nightly_url, None


@routes.post("/v2/customnode/dependency_changes")
async def dependency_changes(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE)
        return Refusal('security_level')

    json_data = await request.json()

    # what the install route and the worker ask for the same row: a row that they would fail is refused as by them
    if asks_for_an_enable(json_data):
        cnr_id = json_data.get('id')
        outcome = core.unified_manager.check_enable(cnr_id)
        if replaces_cnr_with_nightly(cnr_id, outcome) and not is_allowed_security_level('middle+'):
            logging.error(SECURITY_MESSAGE_MIDDLE_P)
            return Refusal('security_level')
    else:
        node_spec_str, nightly_url, refusal = await _install_target(json_data)
        if refusal is not None:
            return refusal

        node_spec = core.unified_manager.resolve_node_spec(node_spec_str)
        if node_spec is None:
            return web.Response(status=400, text=f"Cannot resolve install target: '{node_spec_str}'")

        node_name, version_spec, _ = node_spec
        if not is_install_allowed(version_spec):
            return Refusal('security_level')

        # in a thread, as in the worker: it waits for the registry
        outcome = await asyncio.to_thread(asyncio.run, core.unified_manager.check_install(
            node_name, version_spec, json_data['channel'], json_data['mode'], repo_url=nightly_url, skip_post_install=bool(json_data.get('skip_post_install'))))
    if not outcome.result:
        return web.Response(status=400, text=outcome.msg)
    if not isinstance(outcome, reserved_actions.Plan):
        return web.json_response({'changes': [], 'not_checked': []})

    res = await core.unified_manager.dependency_changes(outcome)
    if not res.result:
        return web.Response(status=422, text=res.msg)

    return web.json_response({'changes': res.items, 'not_checked': res.not_checked})


task_worker_thread:threading.Thread = None

@routes.post("/v2/manager/queue/start")
async def queue_start(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection
    with task_worker_lock:
        finalize_temp_queue_batch()
        return _queue_start()

def _queue_start():
    global task_worker_thread

    if task_worker_thread is not None and task_worker_thread.is_alive():
        return web.Response(status=201) # already in-progress

    task_worker_thread = threading.Thread(target=lambda: asyncio.run(task_worker()))
    task_worker_thread.start()

    return web.Response(status=200)


async def _fix_custom_node(json_data):
    if not is_allowed_security_level('high+'):
        logging.error(SECURITY_MESSAGE_HIGH_P)
        return Refusal('security_level')

    node_id = json_data.get('id')
    node_ver = json_data['version']
    if node_ver != 'unknown':
        node_name = node_id
    else:
        # unknown
        node_name = core.unknown_node_id(json_data['files'][0])

    update_item = json_data.get('ui_id'), node_name, json_data['version']
    temp_queue_batch.append(("fix", update_item))

    return web.Response(status=200)


@routes.post("/v2/customnode/install/git_url")
async def install_custom_node_git_url(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    # goal265 S-A: dedicated-flag gate, decoupled from security_level (spec §1.2).
    if not _dedicated_install_allowed('allow_git_url_install'):
        logging.error(SECURITY_MESSAGE_FLAG_GIT_URL.format(
            listen=args.listen, network_mode=core.get_config()['network_mode']))
        # Only the flag name goes on the wire; the full message is logged above.
        return web.json_response({'reason': 'allow_git_url_install'}, status=403)

    try:
        json_data = await request.json()
        url = json_data['url']
    except (KeyError, TypeError, ValueError):
        url = None
    if not isinstance(url, str):
        return web.Response(status=400, text="Invalid request body: expected JSON object with a 'url' field")

    if git_utils.url_without_credentials(url) != url:
        reason = "An address with a user or a password is not installed from the page: let a credential helper of git give the login for its host, or install it with cm-cli."
        logging.error(reason)
        return web.Response(status=400, text=reason)

    node_id, is_unknown, outcome = await core.check_gitclone_install(url)
    if not outcome.result:
        logging.error(outcome.msg)
        return web.Response(status=400, text=outcome.reason)

    if not isinstance(outcome, reserved_actions.Plan):
        core.take_back_put_off_deletion(outcome)
    change = reserved_actions.request(reservation_key(node_id, is_unknown), outcome)
    if not change:
        logging.info(f"\nAlready installed: '{node_id}'")
        return web.json_response({'changed': False})

    if 'scheduled' in change:
        logging.info("\nThe install is reserved. Restart ComfyUI to carry it out, then refresh the browser.")
    return web.json_response({'changed': True, **change})


@routes.post("/v2/customnode/install/pip")
async def install_custom_node_pip(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    # goal265 S-B: dedicated-flag gate, decoupled from security_level (spec §1.2).
    if not _dedicated_install_allowed('allow_pip_install'):
        logging.error(SECURITY_MESSAGE_FLAG_PIP.format(
            listen=args.listen, network_mode=core.get_config()['network_mode']))
        # Only the flag name goes on the wire; the full message is logged above.
        return web.json_response({'reason': 'allow_pip_install'}, status=403)

    try:
        json_data = await request.json()
        packages = json_data['packages']
    except (KeyError, TypeError, ValueError):
        packages = None
    if not isinstance(packages, str):
        return web.Response(status=400, text="Invalid request body: expected JSON object with a 'packages' field")
    core.pip_install(packages.split(' '))

    return web.Response(status=200)


async def _uninstall_custom_node(json_data):
    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE)
        return Refusal('security_level')

    node_id = json_data.get('id')
    if json_data['version'] != 'unknown':
        is_unknown = False
        node_name = node_id
    else:
        # unknown
        is_unknown = True
        node_name = core.unknown_node_id(json_data['files'][0])

    uninstall_item = json_data.get('ui_id'), node_name, is_unknown
    temp_queue_batch.append(("uninstall", uninstall_item))

    return web.Response(status=200)


async def _update_custom_node(json_data):
    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE)
        return Refusal('security_level')

    node_id = json_data.get('id')
    if json_data['version'] != 'unknown':
        node_name = node_id
    else:
        # unknown
        node_name = core.unknown_node_id(json_data['files'][0])

    update_item = json_data.get('ui_id'), node_name, json_data['version']
    temp_queue_batch.append(("update", update_item))

    return web.Response(status=200)


@routes.post("/v2/manager/queue/update_comfyui")
async def update_comfyui(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection
    _update_comfyui()
    return web.Response(status=200)


def _update_comfyui():
    is_stable = core.get_config()['update_policy'] not in ('nightly', 'nightly-comfyui')
    temp_queue_batch.append(("update-comfyui", ('comfyui', is_stable)))


@routes.get("/v2/comfyui_manager/comfyui_versions")
async def comfyui_versions(request):
    try:
        repo = core.Repo(context.comfy_path)
        try:
            repo.remote(core.get_remote_name(repo)).fetch()
        except (ValueError, git.GitCommandError) as e:
            logging.error(f"[ComfyUI-Manager] Failed to fetch ComfyUI: {core.failure_reason(e)}")
        res, current, latest = core.get_comfyui_versions(repo)
        return web.json_response({'versions': res, 'current': current}, status=200, content_type='application/json')
    except Exception as e:
        logging.error(f"ComfyUI update fail: {e}")

    return web.Response(status=400)


@routes.post("/v2/comfyui_manager/comfyui_switch_version")
async def comfyui_switch_version(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    if not is_allowed_security_level('high+'):
        logging.error(SECURITY_MESSAGE_HIGH_P)
        return web.json_response({'reason': 'security_level'}, status=403)

    try:
        data = await request.json()
        ver = data.get('ver')
        if not ver:
            return web.Response(status=400, text="missing 'ver' field")
        outcome = core.check_switch_comfyui(ver)
        if not outcome.result:
            logging.error(f"[ComfyUI-Manager] {outcome.msg}")
            return web.Response(status=400)
        reserved_actions.request(reserved_actions.COMFYUI_KEY, outcome)
        return web.Response(status=200)
    except json.JSONDecodeError:
        return web.Response(status=400, text="Invalid JSON body")
    except Exception as e:
        logging.error(f"ComfyUI update fail: {e}")
        return web.Response(status=400)


async def _disable_node(json_data):
    node_id = json_data.get('id')
    if json_data['version'] != 'unknown':
        is_unknown = False
        node_name = node_id
    else:
        # unknown
        is_unknown = True
        node_name = core.unknown_node_id(json_data['files'][0])

    update_item = json_data.get('ui_id'), node_name, is_unknown
    temp_queue_batch.append(("disable", update_item))


async def check_whitelist_for_model(item):
    json_obj = await core.get_data_by_mode('cache', 'model-list.json')

    for x in json_obj.get('models', []):
        if x['save_path'] == item['save_path'] and x['base'] == item['base'] and x['filename'] == item['filename'] and x.get('url') == item.get('url'):
            return True

    json_obj = await core.get_data_by_mode('local', 'model-list.json')

    for x in json_obj.get('models', []):
        if x['save_path'] == item['save_path'] and x['base'] == item['base'] and x['filename'] == item['filename'] and x.get('url') == item.get('url'):
            return True
        
    return False


@routes.post("/v2/manager/queue/install_model")
async def install_model(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    json_data = await request.json()
    return await _install_model(json_data)


async def _install_model(json_data):
    if not is_allowed_security_level('middle+'):
        logging.error(SECURITY_MESSAGE_MIDDLE_P)
        return Refusal('security_level')

    # validate request
    if not await check_whitelist_for_model(json_data):
        logging.error(f"[ComfyUI-Manager] Invalid model install request is detected: {json_data}")
        return web.Response(status=400, text="Invalid model install request is detected")

    if not json_data['filename'].endswith('.safetensors') and not is_allowed_security_level('high+'):
        models_json = await core.get_data_by_mode('cache', 'model-list.json', 'default')

        is_belongs_to_whitelist = False
        for x in models_json['models']:
            if x.get('url') == json_data['url']:
                is_belongs_to_whitelist = True
                break

        if not is_belongs_to_whitelist:
            logging.error(SECURITY_MESSAGE_NORMAL_MINUS_MODEL)
            return Refusal('security_level')

    install_item = json_data.get('ui_id'), json_data
    temp_queue_batch.append(("install-model", install_item))

    return web.Response(status=200)


@routes.get("/v2/manager/db_mode")
async def db_mode(request):
    return web.Response(text=core.get_config()['db_mode'], status=200)


@routes.post("/v2/manager/db_mode")
async def set_db_mode_api(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    # Config writes are at the same risk tier as uninstall/update — apply the
    # 'middle' gate consistent with snapshot/remove, etc.
    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE)
        return web.Response(status=403)
    try:
        data = await request.json()
        set_db_mode(data['value'])
        core.write_config()
        return web.Response(status=200)
    except (json.JSONDecodeError, KeyError, TypeError):
        return web.Response(status=400, text='Invalid request')
    except ValueError as e:
        return web.Response(status=400, text=str(e))


@routes.get("/v2/manager/policy/update")
async def update_policy(request):
    return web.Response(text=core.get_config()['update_policy'], status=200)


@routes.post("/v2/manager/policy/update")
async def set_update_policy_api(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE)
        return web.Response(status=403)
    try:
        data = await request.json()
        set_update_policy(data['value'])
        core.write_config()
        return web.Response(status=200)
    except (json.JSONDecodeError, KeyError, TypeError):
        return web.Response(status=400, text='Invalid request')
    except ValueError as e:
        return web.Response(status=400, text=str(e))


@routes.get("/v2/manager/policy/dependency")
async def dependency_policy(request):
    return web.Response(text=core.get_config()['dependency_policy'], status=200)


@routes.post("/v2/manager/policy/dependency")
async def set_dependency_policy_api(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE)
        return web.Response(status=403)
    try:
        data = await request.json()
        set_dependency_policy(data['value'])
        core.write_config()
        return web.Response(status=200)
    except (json.JSONDecodeError, KeyError, TypeError):
        return web.Response(status=400, text='Invalid request')
    except ValueError as e:
        return web.Response(status=400, text=str(e))


@routes.get("/v2/manager/channel_url_list")
async def channel_url_list(request):
    channels = core.get_channel_dict()
    selected = 'custom'
    selected_url = core.get_config()['channel_url']

    for name, url in channels.items():
        if url == selected_url:
            selected = name
            break

    res = {'selected': selected,
           'list': core.get_channel_list()}
    return web.json_response(res, status=200)


@routes.post("/v2/manager/channel_url_list")
async def set_channel_url(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection

    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE)
        return web.Response(status=403)
    try:
        data = await request.json()
        channels = core.get_channel_dict()
        channel_url = channels.get(data['value'])
        if channel_url is None:
            # Reject unknown channel name explicitly instead of silent no-op.
            # Parity with glob set_channel_url (comfyui_manager/glob/manager_server.py)
            # and with set_db_mode / set_update_policy whitelist enforcement.
            return web.Response(
                status=400,
                text=f"Invalid channel name {data['value']!r}; "
                     f"must be one of {sorted(channels.keys())}",
            )
        core.get_config()['channel_url'] = channel_url
        core.write_config()
        return web.Response(status=200)
    except (json.JSONDecodeError, KeyError):
        return web.Response(status=400, text='Invalid request')


@routes.get("/v2/manager/notice")
async def get_notice(request):
    url = "github.com"
    path = "/ltdrdata/ltdrdata.github.io/wiki/News"

    try:
        async with aiohttp.ClientSession(trust_env=True, connector=manager_util.aiohttp_connector()) as session:
            async with session.get(f"https://{url}{path}") as response:
                if response.status == 200:
                    # html_content = response.read().decode('utf-8')
                    html_content = await response.text()

                    pattern = re.compile(r'<div class="markdown-body">([\s\S]*?)</div>')
                    match = pattern.search(html_content)

                    if match:
                        # Remote page content lands in innerHTML on the client:
                        # keep formatting markup only.
                        markdown_content = html_utils.sanitize_html_fragment(match.group(1))
                        version_tag = os.environ.get('__COMFYUI_DESKTOP_VERSION__')
                        if version_tag is not None:
                            markdown_content += f"<HR>ComfyUI: {version_tag} [Desktop]"
                        else:
                            version_tag = context.get_comfyui_tag()
                            if version_tag is None:
                                markdown_content += f"<HR>ComfyUI: {core.comfy_ui_revision}[{comfy_ui_hash[:6]}]({core.comfy_ui_commit_datetime.date()})"
                            else:
                                markdown_content += (f"<HR>ComfyUI: {version_tag}<BR>"
                                                     f"&nbsp; &nbsp; &nbsp; &nbsp; &nbsp;({core.comfy_ui_commit_datetime.date()})")
                        # markdown_content += f"<BR>&nbsp; &nbsp; &nbsp; &nbsp; &nbsp;()"
                        markdown_content += f"<BR>Manager: {core.version_str}"

                        try:
                            if '__COMFYUI_DESKTOP_VERSION__' not in os.environ:
                                if core.comfy_ui_commit_datetime == datetime(1900, 1, 1, 0, 0, 0):
                                    markdown_content = '<P style="text-align: center; color:red; background-color:white; font-weight:bold">Your ComfyUI isn\'t git repo.</P>' + markdown_content
                                elif core.comfy_ui_required_commit_datetime.date() > core.comfy_ui_commit_datetime.date():
                                    markdown_content = '<P style="text-align: center; color:red; background-color:white; font-weight:bold">Your ComfyUI is too OUTDATED!!!</P>' + markdown_content
                        except Exception:
                            pass

                        return web.Response(text=markdown_content, status=200)
                    else:
                        return web.Response(text="Unable to retrieve Notice", status=200)
                else:
                    return web.Response(text="Unable to retrieve Notice", status=200)
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        logging.warning(f"[ComfyUI-Manager] Unable to retrieve Notice: {type(e).__name__}: {e}")
        return web.Response(text="Unable to retrieve Notice", status=200)


boot_id = uuid.uuid4().hex


@routes.get("/v2/manager/boot_id")
async def get_boot_id(request):
    return web.Response(text=boot_id, status=200)


# legacy /manager/notice

@routes.post("/v2/manager/reboot")
def restart(request):
    rejection = manager_security.reject_non_json_post(request)
    if rejection is not None:
        return rejection
    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE)
        return web.json_response({'reason': 'security_level'}, status=403)

    try:
        sys.stdout.close_log()
    except Exception:
        pass

    if '__COMFY_CLI_SESSION__' in os.environ:
        with open(os.path.join(os.environ['__COMFY_CLI_SESSION__'] + '.reboot'), 'w'):
            pass

        print("\nRestarting...\n\n")  # This printing should not be logging - that will be ugly
        exit(0)

    print("\nRestarting... [Legacy Mode]\n\n")  # This printing should not be logging - that will be ugly

    cmds = manager_util.build_restart_command(sys.argv, drop_args=('--windows-standalone-build',))

    print(f"Command: {cmds}", flush=True)

    return os.execv(sys.executable, cmds)


@routes.get("/v2/manager/version")
async def get_version(request):
    return web.Response(text=core.version_str, status=200)


async def _confirm_try_install(sender, custom_node_url, msg):
    try:
        json_obj = await core.get_data_by_mode('default', 'custom-node-list.json')

        sender = manager_util.sanitize_tag(sender)
        msg = manager_util.sanitize_tag(msg)
        target = core.lookup_customnode_by_url(json_obj, custom_node_url)
    except Exception as e:
        logging.error(f"[ComfyUI Manager API] Failed to try install '{custom_node_url}' - {type(e).__name__}: {e}")
        return

    if target is not None:
        PromptServer.instance.send_sync("cm-api-try-install-customnode",
                                        {"sender": sender, "target": target, "msg": msg})
    else:
        logging.error(f"[ComfyUI Manager API] Failed to try install - Unknown nodepack url '{custom_node_url}'")


def confirm_try_install(sender, custom_node_url, msg):
    asyncio.run_coroutine_threadsafe(_confirm_try_install(sender, custom_node_url, msg), PromptServer.instance.loop)


cm_global.register_api('cm.try-install-custom-node', confirm_try_install)


async def default_cache_update():
    core.refresh_channel_dict()
    channel_url = core.get_config()['channel_url']
    async def get_cache(filename):
        try:
            if core.get_config()['default_cache_as_channel_url']:
                uri = f"{channel_url}/{filename}"
            else:
                uri = f"{core.DEFAULT_CHANNEL}/{filename}"

            cache_uri = str(manager_util.simple_hash(uri)) + '_' + filename
            cache_uri = os.path.join(manager_util.cache_dir, cache_uri)

            json_obj = await manager_util.get_data(uri, True)

            if manager_util.write_cache_file(cache_uri, json_obj):
                logging.info(f"[ComfyUI-Manager] default cache updated: {uri}")
        except Exception as e:
            logging.error(f"[ComfyUI-Manager] Failed to perform initial fetching '{filename}': {e}")
            traceback.print_exc()

    if core.get_config()['network_mode'] != 'offline':
        a = get_cache("custom-node-list.json")
        b = get_cache("extension-node-map.json")
        c = get_cache("model-list.json")
        d = get_cache("github-stats.json")

        await asyncio.gather(a, b, c, d)

        if core.get_config()['network_mode'] == 'private':
            logging.info("[ComfyUI-Manager] The private comfyregistry is not yet supported in `network_mode=private`.")
            await core.unified_manager.reload('remote', dont_wait=False, update_cnr_map=False)
        else:
            # load at least once
            await core.unified_manager.reload('remote', dont_wait=False)
            try:
                await core.unified_manager.get_custom_nodes(channel_url, 'remote')
            except core.InvalidChannel as e:
                logging.warning(f"[ComfyUI-Manager] {e.reason}")
    else:
        await core.unified_manager.reload('remote', dont_wait=False, update_cnr_map=False)

    core.check_invalid_nodes()
    logging.info("[ComfyUI-Manager] All startup tasks have been completed.")


threading.Thread(target=lambda: asyncio.run(default_cache_update())).start()

if not os.path.exists(context.manager_config_path):
    core.get_config()
    core.write_config()


# policy setup
# WI-V: removed stale references to reinstall_custom_node / install_custom_node /
# fix_custom_node — these legacy handlers were deleted in prior refactors
# (likely the CSRF POST-conversion / security level work). Their remaining
# add_handler_policy() calls raised NameError at module import, aborting
# `comfyui_manager.start()`'s legacy branch before EXTENSION_WEB_DIRS could
# register the legacy-UI JS directory — which is why the legacy Manager
# button never rendered in the ComfyUI toolbar for Playwright tests.
manager_security.add_handler_policy(install_custom_node_git_url, manager_security.HANDLER_POLICY.MULTIPLE_REMOTE_BAN_NOT_PERSONAL_CLOUD)
manager_security.add_handler_policy(install_custom_node_pip, manager_security.HANDLER_POLICY.MULTIPLE_REMOTE_BAN_NOT_PERSONAL_CLOUD)
manager_security.add_handler_policy(install_model, manager_security.HANDLER_POLICY.MULTIPLE_REMOTE_BAN_NOT_PERSONAL_CLOUD)
