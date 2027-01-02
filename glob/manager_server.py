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
import glob
import json
from datetime import datetime

from server import PromptServer
import manager_core as core
import manager_util
import cm_global
import logging
import asyncio
import queue

import manager_downloader
import manager_migration


logging.info(f"### Loading: ComfyUI-Manager ({core.version_str})")
logging.info("[ComfyUI-Manager] network_mode: " + core.get_config()['network_mode'])

comfy_ui_hash = "-"
comfyui_tag = None

SECURITY_MESSAGE_MIDDLE_OR_BELOW = "ERROR: To use this action, security_level must be any value other than 'strong' (allowed: normal, normal-, weak). security_level is read once at ComfyUI startup, so changing it needs a restart, done with the server down: STOP ComfyUI, edit config.ini, then start it again. Please contact the administrator.\nReference: https://github.com/ltdrdata/ComfyUI-Manager#security-policy"
SECURITY_MESSAGE_NORMAL_MINUS = "ERROR: To use this feature, you must either set '--listen' to a local IP and set the security level to 'normal-' or lower, or set the security level to 'weak'. Please contact the administrator.\nReference: https://github.com/ltdrdata/ComfyUI-Manager#security-policy"
SECURITY_MESSAGE_GENERAL = "ERROR: This installation is not allowed in this security_level. Please contact the administrator.\nReference: https://github.com/ltdrdata/ComfyUI-Manager#security-policy"
SECURITY_MESSAGE_NORMAL_MINUS_MODEL = "ERROR: Downloading models not in '.safetensors' format is only allowed for models registered in the 'default' channel at this security level. To download this model, set security_level to 'weak' - or to 'normal-' if ComfyUI is listening on a loopback address (--listen 127.0.0.1 or ::1). Both security_level and the listen address are read once at ComfyUI startup, so changing either needs a restart, done with the server down: stop ComfyUI, edit config.ini, then start it again."
SECURITY_MESSAGE_FLAG_GIT_URL = "ERROR: This action requires BOTH: (1) 'allow_git_url_install = true' in config.ini ([default] section), AND (2) ComfyUI launched with a loopback --listen (127.0.0.1 or ::1) - currently listening on {listen}. BOTH values are read once at ComfyUI startup, so changing either one needs a restart, done with the server down: STOP ComfyUI, change the setting, then start it again. Both are independent of security_level. Reference: https://github.com/ltdrdata/ComfyUI-Manager#security-policy"
SECURITY_MESSAGE_FLAG_PIP = "ERROR: This action requires BOTH: (1) 'allow_pip_install = true' in config.ini ([default] section), AND (2) ComfyUI launched with a loopback --listen (127.0.0.1 or ::1) - currently listening on {listen}. BOTH values are read once at ComfyUI startup, so changing either one needs a restart, done with the server down: STOP ComfyUI, change the setting, then start it again. Both are independent of security_level. Reference: https://github.com/ltdrdata/ComfyUI-Manager#security-policy"
SECURITY_MESSAGE_BLOCKED_RISK = "ERROR: This nodepack is classified as blocked-risk and cannot be installed at any security_level. This is not a configuration problem - contact the administrator if you believe the classification is wrong.\nReference: https://github.com/ltdrdata/ComfyUI-Manager#security-policy"

routes = PromptServer.instance.routes


def has_per_queue_preview():
    """
    Check if ComfyUI PR #11261 (per-queue live preview override) is merged

    Returns:
        bool: True if ComfyUI has per-queue preview feature
    """
    try:
        import latent_preview
        return hasattr(latent_preview, 'set_preview_method')
    except ImportError:
        return False


# Detect ComfyUI per-queue preview override feature (PR #11261)
COMFYUI_HAS_PER_QUEUE_PREVIEW = has_per_queue_preview()


def console_text(msg, stream):
    # A character the console cannot show must not end the thread that reads the child process.
    encoding = getattr(stream, 'encoding', None) or 'utf-8'
    return msg.encode(encoding, errors='replace').decode(encoding)


def handle_stream(stream, prefix):
    stream.reconfigure(encoding=locale.getpreferredencoding(), errors='replace')
    for msg in stream:
        msg = console_text(msg, sys.stderr if prefix == '[!]' else sys.stdout)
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
import latent_preview

def is_loopback(address):
    import ipaddress
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def is_dedicated_install_allowed(flag_value: bool, listen_address: str) -> bool:
    """P-direct predicate (adopter-degraded form): flag AND loopback.

    Pure helper for the dedicated install flags
    (allow_git_url_install / allow_pip_install) — callers pass the
    flag value from their own config read and the listener address
    from the CLI arguments (request-time evaluation; the import-time
    snapshot above is NOT consulted).
    """
    return bool(flag_value) and is_loopback(listen_address)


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
    if not manager_migration.has_system_user_api():
        return False

    if level == 'block':
        return False
    elif level == 'high':
        if is_local_mode:
            return core.get_config()['security_level'] in ['weak', 'normal-']
        else:
            return core.get_config()['security_level'] == 'weak'
    elif level == 'middle':
        return core.get_config()['security_level'] in ['weak', 'normal', 'normal-']
    else:
        return True


async def get_risky_level(files, pip_packages):
    json_data1 = await core.get_data_by_mode('local', 'custom-node-list.json')
    json_data2 = await core.get_data_by_mode('cache', 'custom-node-list.json', channel_url=core.DEFAULT_CHANNEL)

    all_urls = set()
    for x in json_data1['custom_nodes'] + json_data2['custom_nodes']:
        all_urls.update(x.get('files', []))

    for x in files:
        if x not in all_urls:
            return "high"

    all_pip_packages = set()
    for x in json_data1['custom_nodes'] + json_data2['custom_nodes']:
        all_pip_packages.update(x.get('pip', []))

    for p in pip_packages:
        if p not in all_pip_packages:
            return "block"

    return "middle"


class ManagerFuncsInComfyUI(core.ManagerFuncs):
    def is_flagged_install_allowed(self):
        return core.get_config()['allow_flagged_nodepack_install'] or manager_util.is_loopback_listener(args.listen)

    def get_current_preview_method(self):
        if args.preview_method == latent_preview.LatentPreviewMethod.Auto:
            return "auto"
        elif args.preview_method == latent_preview.LatentPreviewMethod.Latent2RGB:
            return "latent2rgb"
        elif args.preview_method == latent_preview.LatentPreviewMethod.TAESD:
            return "taesd"
        else:
            return "none"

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

sys.path.append('../..')

from manager_downloader import download_url, download_url_with_agent

core.comfy_path = os.path.dirname(folder_paths.__file__)
core.js_path = os.path.join(core.comfy_path, "web", "extensions")

local_db_model = os.path.join(manager_util.comfyui_manager_path, "model-list.json")
local_db_custom_node_list = os.path.join(manager_util.comfyui_manager_path, "custom-node-list.json")
local_db_extension_node_mappings = os.path.join(manager_util.comfyui_manager_path, "extension-node-map.json")


def set_preview_method(method):
    if method == 'auto':
        args.preview_method = latent_preview.LatentPreviewMethod.Auto
    elif method == 'latent2rgb':
        args.preview_method = latent_preview.LatentPreviewMethod.Latent2RGB
    elif method == 'taesd':
        args.preview_method = latent_preview.LatentPreviewMethod.TAESD
    else:
        args.preview_method = latent_preview.LatentPreviewMethod.NoPreviews

    core.get_config()['preview_method'] = method


if COMFYUI_HAS_PER_QUEUE_PREVIEW:
    logging.info(
        "[ComfyUI-Manager] ComfyUI per-queue preview override detected (PR #11261). "
        "Manager's preview method feature is disabled. "
        "Use ComfyUI's --preview-method CLI option or 'Settings > Execution > Live preview method'."
    )
elif args.preview_method == latent_preview.LatentPreviewMethod.NoPreviews:
    set_preview_method(core.get_config()['preview_method'])
else:
    logging.warning(
        "[ComfyUI-Manager] Since --preview-method is set, "
        "ComfyUI-Manager's preview method feature will be ignored."
    )


ALLOWED_COMPONENT_POLICIES = ('workflow', 'higher', 'mine')
ALLOWED_UPDATE_POLICIES = ('stable-comfyui', 'nightly-comfyui')
ALLOWED_DEPENDENCY_POLICIES = ('none', 'ask')
ALLOWED_DB_MODES = ('cache', 'local', 'remote')


def set_component_policy(mode):
    if mode not in ALLOWED_COMPONENT_POLICIES:
        raise ValueError(f"Invalid component_policy {mode!r}; must be one of {ALLOWED_COMPONENT_POLICIES}")
    core.get_config()['component_policy'] = mode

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

def _comfyui_git_dir_hint(comfy_dir, *, dubious_ownership=False):
    if comfy_dir and os.path.exists(os.path.join(comfy_dir, ".git")):
        ownership = " Git reports dubious ownership." if dubious_ownership else ""
        return (f"ComfyUI has a .git entry at {comfy_dir}, but Manager could not read its revision."
                f"{ownership} Check the checkout's validity, ownership and permissions. "
                "If Git reports dubious ownership, verify the owner and contents before explicitly "
                "trusting this directory via Git's safe.directory setting.")
    return None


def print_comfyui_version():
    global comfy_ui_hash
    global comfyui_tag

    is_detached = False
    try:
        repo = git.Repo(os.path.dirname(folder_paths.__file__))
        core.comfy_ui_revision = len(list(repo.iter_commits('HEAD')))

        comfy_ui_hash = repo.head.commit.hexsha
        cm_global.variables['comfyui.revision'] = core.comfy_ui_revision

        core.comfy_ui_commit_datetime = repo.head.commit.committed_datetime
        cm_global.variables['comfyui.commit_datetime'] = core.comfy_ui_commit_datetime

        is_detached = repo.head.is_detached
        current_branch = repo.active_branch.name

        comfyui_tag = core.get_comfyui_tag()

        try:
            if not os.environ.get('__COMFYUI_DESKTOP_VERSION__') and core.comfy_ui_commit_datetime.date() < core.comfy_ui_required_commit_datetime.date():
                logging.warning(f"\n\n## [WARN] ComfyUI-Manager: Your ComfyUI version ({core.comfy_ui_revision})[{core.comfy_ui_commit_datetime.date()}] is too old. Please update to the latest version. ##\n\n")
        except:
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
    except Exception as e:
        if is_detached:
            logging.info(f"### ComfyUI Revision: {core.comfy_ui_revision} [{comfy_ui_hash[:8]}] *DETACHED | Released on '{core.comfy_ui_commit_datetime.date()}'")
        else:
            hint = _comfyui_git_dir_hint(os.path.dirname(folder_paths.__file__),
                                         dubious_ownership="detected dubious ownership" in str(e))
            logging.info(f"### ComfyUI Revision: UNKNOWN ({hint})" if hint else "### ComfyUI Revision: UNKNOWN (The currently installed ComfyUI is not a Git repository)")


core.setup_git_executable()
print_comfyui_version()

# Expand Server api

from aiohttp import web
import aiohttp
import zipfile
import urllib.request


def security_403_response(flag_token=None):
    """Return appropriate 403 response based on ComfyUI version.

    When `flag_token` is given (dedicated install flag denials), the
    body names the responsible flag instead of "security_level". The
    `comfyui_outdated` branch stays the FIRST check regardless, and
    no-arg callers keep today's body byte-identical.
    """
    if not manager_migration.has_system_user_api():
        return web.json_response({"error": "comfyui_outdated"}, status=403)
    if flag_token is not None:
        return web.json_response({"error": flag_token}, status=403)
    return web.json_response({"error": "security_level"}, status=403)


def _reject_non_json_content_type(request):
    """A page of another origin can make a browser send a POST without a CORS
    preflight: as a form, or with no Content-Type at all, with or without a body.
    ``request.json()`` parses a body whatever its Content-Type. The page cannot
    send application/json without a preflight.
    """
    if request.content_type != 'application/json':
        return web.Response(
            status=400,
            text='Invalid Content-Type for this endpoint. Use application/json.',
        )
    return None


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


task_queue = queue.Queue()
nodepack_result = {}
model_result = {}
tasks_in_progress = set()
task_worker_lock = threading.Lock()
update_check_done = threading.Event()
update_check_done.set()
update_check_lock = threading.Lock()
update_check_paths = {}
update_check_ui_ids = set()

async def task_worker():
    global task_queue
    global nodepack_result
    global model_result
    global tasks_in_progress

    async def do_install(item, operation) -> str:
        ui_id, node_spec_str, channel, mode, skip_post_install, nightly_url = item

        try:
            node_spec = core.unified_manager.resolve_node_spec(node_spec_str)
            if node_spec is None:
                logging.error(f"Cannot resolve install target: '{node_spec_str}'")
                return f"Cannot resolve install target: '{node_spec_str}'"

            node_name, version_spec, is_specified = node_spec
            if operation == 'reinstall':
                res = await core.unified_manager.reinstall_by_id(node_name, version_spec, channel, mode, repo_url=nightly_url)
            else:
                res = await core.unified_manager.install_by_id(node_name, version_spec, channel, mode, return_postinstall=skip_post_install, repo_url=nightly_url)
            # discard post install if skip_post_install mode

            if res.action not in ['skip', 'enable', 'install-git', 'install-cnr', 'switch-cnr']:
                logging.error(f"[ComfyUI-Manager] Installation failed:\n{res.msg}")
                return res.msg

            elif not res.result:
                logging.error(f"[ComfyUI-Manager] Installation failed:\n{res.msg}")
                return res.msg

            return 'success'
        except Exception:
            traceback.print_exc()
            return f"Installation failed:\n{node_spec_str}"

    async def do_update(item):
        ui_id, node_name, node_ver = item

        try:
            res = core.unified_manager.unified_update(node_name, node_ver)

            if res.ver == 'unknown':
                url = core.unified_manager.unknown_active_nodes.get(node_name, (None,))[0]
                try:
                    title = core.unknown_node_id(url)
                except Exception:
                    title = node_name
            else:
                url = core.unified_manager.cnr_map[node_name].get('repository')
                title = core.unified_manager.cnr_map[node_name]['name']

            manager_util.clear_pip_cache()

            if url is not None:
                base_res = {'url': url, 'title': title}
            else:
                base_res = {'title': title}

            if res.result:
                if res.action == 'skip':
                    base_res['msg'] = 'skip'
                    return base_res
                else:
                    base_res['msg'] = 'success'
                    return base_res

            base_res['msg'] = res.msg or f"An error occurred while updating '{node_name}'."
            logging.error(f"\nERROR: An error occurred while updating '{node_name}': {res.msg} (res.result={res.result}, res.action={res.action})")
            return base_res
        except Exception:
            traceback.print_exc()

        return {'msg':f"An error occurred while updating '{node_name}'."}

    async def do_update_comfyui(is_stable) -> str:
        try:
            repo_path = os.path.dirname(folder_paths.__file__)
            latest_tag = None
            if is_stable:
                res, latest_tag = core.update_to_stable_comfyui(repo_path)
            else:
                res = core.update_path(repo_path)

            if res == "updated":
                if is_stable:
                    logging.info("ComfyUI is updated to latest stable version.")
                    return "success-stable-"+latest_tag
                else:
                    logging.info("ComfyUI is updated to latest nightly version.")
                    return "success-nightly"
            else:  # skipped
                logging.info("ComfyUI is up-to-date.")
                return "skip"

        except Exception as e:
            traceback.print_exc()
            return core.failure_reason(e)

    async def do_fix(item) -> str:
        ui_id, node_name, node_ver = item

        try:
            res = core.unified_manager.unified_fix(node_name, node_ver)

            if res.result:
                return 'success'
            else:
                logging.error(res.msg)

            logging.error(f"\nERROR: An error occurred while fixing '{node_name}@{node_ver}'.")
        except Exception:
            traceback.print_exc()

        return f"An error occurred while fixing '{node_name}@{node_ver}'."

    async def do_uninstall(item) -> str:
        ui_id, node_name, is_unknown = item

        try:
            res = core.unified_manager.unified_uninstall(node_name, is_unknown)

            if res.result:
                return 'success'

            logging.error(f"\nERROR: An error occurred while uninstalling '{node_name}'.")
        except Exception:
            traceback.print_exc()

        return f"An error occurred while uninstalling '{node_name}'."

    async def do_disable(item) -> str:
        ui_id, node_name, is_unknown = item

        try:
            res = core.unified_manager.unified_disable(node_name, is_unknown)

            if res.result:
                return 'success'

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

    def installed_folders():
        try:
            return dict(core.installed_pack_entries())
        except Exception:
            traceback.print_exc()
            return None

    stats = {}
    any_restart_required = False

    while True:
        done_count = len(nodepack_result) + len(model_result)
        total_count = done_count + task_queue.qsize()

        if task_queue.empty():
            logging.info(f"\n[ComfyUI-Manager] Queued works are completed.\n{stats}")

            logging.info("\nAfter restarting ComfyUI, please refresh the browser.")
            PromptServer.instance.send_sync("cm-queue-status",
                                            {'status': 'done',
                                             'nodepack_result': nodepack_result, 'model_result': model_result,
                                             'restart_required': any_restart_required,
                                             'total_count': total_count, 'done_count': done_count})
            nodepack_result = {}
            task_queue = queue.Queue()
            return  # terminate worker thread

        with task_worker_lock:
            kind, item = task_queue.get()
            tasks_in_progress.add((kind, item[0]))

        # a check fetches the repositories of the nodepacks, which a model download and an update of ComfyUI do not touch
        if kind not in ('install-model', 'update-comfyui'):
            update_check_done.wait()

        change_shows_in_installed = kind in ('install', 'disable', 'update')
        installed = installed_folders() if change_shows_in_installed else None

        try:
            if kind in ('install', 'reinstall'):
                msg = await do_install(item, kind)
            elif kind == 'install-model':
                msg = await do_install_model(item)
            elif kind == 'update':
                msg = await do_update(item)
            elif kind == 'update-main':
                msg = await do_update(item)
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
            if kind == 'install-model':
                model_result[ui_id] = msg
                ui_target = "model_manager"
            elif kind == 'update-main':
                nodepack_result[ui_id] = msg
                ui_target = "main"
            elif kind == 'update-comfyui':
                nodepack_result['comfyui'] = msg
                ui_target = "main"
            elif kind == 'update':
                nodepack_result[ui_id] = msg['msg']
                ui_target = "nodepack_manager"
            else:
                nodepack_result[ui_id] = msg
                ui_target = "nodepack_manager"

        if installed is not None and nodepack_result[ui_id] != 'success':
            restart_required = installed_folders() != installed
        else:
            restart_required = ui_target == "nodepack_manager"

        any_restart_required = any_restart_required or restart_required
        stats[kind] = stats.get(kind, 0) + 1

        PromptServer.instance.send_sync("cm-queue-status",
                                        {'status': 'in_progress', 'target': item[0], 'ui_target': ui_target, 'restart_required': restart_required,
                                         'total_count': total_count, 'done_count': done_count})


@routes.get("/customnode/getmappings")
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


@routes.post("/customnode/fetch_updates")
async def fetch_updates(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    return web.json_response(
        {
            "error": "This endpoint has been deprecated",
            "message": "Repository fetching is no longer supported. Please ask for a check with /customnode/check_update.",
            "deprecated": True,
        },
        status=410,
    )
    
def collect_node_types_in_graph(graph, subgraph_definitions, node_set, workflow_file_path, visited_subgraph_ids):
    """
    collect the node type info of a single graph (the root workflow, or a subgraph definition)
    into node_set, recursing into any subgraph that the graph instantiates
    """
    # a subgraph definition can carry its own nested definitions - register them before walking the nodes
    nested_definitions = graph.get("definitions")
    if isinstance(nested_definitions, dict):
        nested_subgraphs = nested_definitions.get("subgraphs")
        if isinstance(nested_subgraphs, list):
            for subgraph in nested_subgraphs:
                if isinstance(subgraph, dict) and "id" in subgraph:
                    subgraph_definitions.setdefault(subgraph["id"], subgraph)

    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        logging.warning(f"{workflow_file_path} has a malformed 'nodes' value - skipping this graph")
        return

    for node in nodes:
        # a malformed entry shouldn't take the whole workflow down with it
        if not isinstance(node, dict):
            logging.warning(f"Found a non-object node in {workflow_file_path} - skipping it")
            continue
        if "id" not in node:
            logging.warning("Found a node with no ID - possibly corrupt/invalid workflow?")
            continue
        # if there's no type, throw a warning
        if "type" not in node:
            logging.warning(f"Node type not found in {workflow_file_path} for node ID {node['id']}")
            # skip to next node
            continue

        node_type = node["type"]
        # an unhashable type (list/dict) would blow up the subgraph lookup below, and any
        # non-string is junk in the report either way
        if not isinstance(node_type, str):
            logging.warning(f"Node {node['id']} has a non-string type in {workflow_file_path} - skipping it")
            continue

        # a node whose type is a subgraph id is an instance of that subgraph, not a real node type:
        # descend into the definition instead of reporting the (meaningless) subgraph uuid
        if node_type in subgraph_definitions:
            # guard against a subgraph that (directly or indirectly) instantiates itself
            if node_type not in visited_subgraph_ids:
                visited_subgraph_ids.add(node_type)
                collect_node_types_in_graph(subgraph_definitions[node_type], subgraph_definitions, node_set,
                                            workflow_file_path, visited_subgraph_ids)
            continue

        node_data_to_return = {"type": node_type}
        properties = node.get("properties")
        if not isinstance(properties, dict):
            logging.warning(f"Node {node['id']} has no properties field - can't determine cnr_id")
        else:
            for property_key in ["cnr_id", "ver"]:
                if property_key in properties:
                    # a non-string cnr_id reaches findPackageByCnrId on the client, where
                    # cnrId.toLowerCase() throws and takes the whole usage analysis with it
                    if property_key == "cnr_id" and not isinstance(properties[property_key], str):
                        logging.warning(f"Node {node['id']} has a non-string cnr_id in {workflow_file_path} - ignoring it")
                        continue
                    node_data_to_return[property_key] = properties[property_key]

        # add it to the list for this workflow
        if not node_data_to_return in node_set:
            node_set.append(node_data_to_return)


@routes.get("/customnode/get_node_types_in_workflows")
async def get_node_types_in_workflows(request):
    try:
        # get our username from the request header
        user_id = PromptServer.instance.user_manager.get_request_user_id(request)

        # get the base workflow directory (TODO: figure out if non-standard directories are possible, and how to find them)
        workflow_files_base_path = os.path.abspath(os.path.join(folder_paths.get_user_directory(), user_id, "workflows"))

        logging.debug(f"workflows base path: {workflow_files_base_path}")

        # workflow directory doesn't actually exist, return 204 (No Content)
        if not os.path.isdir(workflow_files_base_path):
            logging.debug("workflows base path doesn't exist - nothing to do...")
            return web.Response(status=204)

        # get all JSON files under the workflow directory
        workflow_file_relative_paths: list[str] = glob.glob(pathname="**/*.json", root_dir=workflow_files_base_path, recursive=True)

        logging.debug(f"found the following workflows: {workflow_file_relative_paths}")

        # set up our list of workflow/node-lists
        workflow_node_mappings: list[dict[str, str | list[str]]] = []

        # iterate over each found JSON file
        for workflow_file_path in workflow_file_relative_paths:

            try:
                workflow_file_absolute_path = os.path.abspath(os.path.join(workflow_files_base_path, workflow_file_path))
                logging.debug(f"starting work on {workflow_file_absolute_path}")
                # load the JSON file
                with open(workflow_file_absolute_path, "r", encoding="utf-8-sig") as workflow_file:
                    workflow_file_data = json.load(workflow_file)

                # make sure there's a nodes key (otherwise this might not actually be a workflow file)
                if "nodes" not in workflow_file_data:
                    logging.warning(f"{workflow_file_path} has no 'nodes' key (possibly invalid?) - skipping...")
                    # skip to next file
                    continue

                # now this looks like a valid file, so let's get to work
                new_mapping = {"workflow_file_name": workflow_file_path}
                # we can't use an actual set, because you can't use dicts as set members
                node_set = []

                # subgraph definitions are stored flat at the root of the workflow, keyed by their uuid;
                # nodes inside them never appear in the root "nodes" list, so they have to be walked separately
                subgraph_definitions = {}
                definitions = workflow_file_data.get("definitions")
                if isinstance(definitions, dict):
                    for subgraph in definitions.get("subgraphs", []):
                        if isinstance(subgraph, dict) and "id" in subgraph:
                            subgraph_definitions[subgraph["id"]] = subgraph

                collect_node_types_in_graph(workflow_file_data, subgraph_definitions, node_set,
                                            workflow_file_path, set())

                # annoyingly, Python can't serialize sets to JSON
                new_mapping["node_types"] = list(node_set)
                workflow_node_mappings.append(new_mapping)

            except Exception as e:
                logging.warning(f"Couldn't open {workflow_file_path}: {e}")

        return web.json_response(workflow_node_mappings, content_type='application/json')
    except:
        traceback.print_exc()
        return web.Response(status=500)


@routes.post("/manager/queue/update_all")
async def update_all(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp
    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE_OR_BELOW)
        return security_403_response()

    with task_worker_lock:
        is_processing = task_worker_thread is not None and task_worker_thread.is_alive()
        if is_processing:
            return web.Response(status=401)

    await core.save_snapshot_with_postfix('autosave')

    json_data = await request.json()
    mode = json_data.get("mode", "default")

    if mode == "local":
        channel = 'local'
    else:
        channel = core.get_config()['channel_url']

    await core.unified_manager.reload(mode)
    await core.unified_manager.get_custom_nodes(channel, mode)

    for k, v in core.unified_manager.active_nodes.items():
        if k == 'comfyui-manager':
            # skip updating comfyui-manager if desktop version
            if os.environ.get('__COMFYUI_DESKTOP_VERSION__'):
                continue

        update_item = k, k, v[0]
        task_queue.put(("update-main", update_item))

    for k, v in core.unified_manager.unknown_active_nodes.items():
        if k == 'comfyui-manager':
            # skip updating comfyui-manager if desktop version
            if os.environ.get('__COMFYUI_DESKTOP_VERSION__'):
                continue

        if v[1] in core.unified_manager.invalid_installations:
            continue

        update_item = k, k, 'unknown'
        task_queue.put(("update-main", update_item))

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
        url = manager_util.unescape_html_entities(match.group(2))
        hrefs.append(manager_util.sanitize_url(url))
        text = manager_util.escape_html_text(match.group(1))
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
        lambda m: manager_util.escape_html_attribute(hrefs[int(m.group(1))]),
        result_text,
    )


def populate_markdown(x):
    if 'description' in x:
        x['description'] = convert_markdown_to_html(x['description'])

    if 'name' in x:
        x['name'] = manager_util.sanitize_tag(x['name'])

    if 'title' in x:
        x['title'] = manager_util.sanitize_tag(x['title'])


# freeze imported version
startup_time_installed_node_packs = core.get_installed_node_packs()
@routes.get("/customnode/installed")
async def installed_list(request):
    mode = request.query.get('mode', 'default')

    if mode == 'imported':
        res = startup_time_installed_node_packs
    else:
        res = core.get_installed_node_packs()

    return web.json_response(res, content_type='application/json')


@routes.post("/customnode/check_update")
async def check_update(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    json_data = await request.json()
    mode = json_data["mode"]
    ui_id = json_data["ui_id"]

    if mode == "local":
        channel = 'local'
    else:
        channel = core.get_config()['channel_url']

    paths = {}
    # This route only checks Git paths. Do not yield for display-only dates
    # after the listing snapshot, before reading its corresponding live maps.
    for k, v in (await core.get_unified_total_nodes(channel, mode, 'cache', include_installed_at=False)).items():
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


@routes.get("/customnode/getlist")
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

    for v in node_packs.values():
        populate_markdown(v)

    if channel != 'local':
        found = 'custom'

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


@routes.get("/externalmodel/getlist")
async def fetch_externalmodel_list(request):
    # The model list is only allowed in the default channel, yet.
    json_obj = await core.get_data_by_mode(request.rel_url.query.get("mode", "cache"), 'model-list.json')

    check_model_installed(json_obj)

    for x in json_obj['models']:
        populate_markdown(x)

    return web.json_response(json_obj, content_type='application/json')


@PromptServer.instance.routes.get("/snapshot/getlist")
async def get_snapshot_list(request):
    items = [f[:-5] for f in os.listdir(core.manager_snapshot_path) if f.endswith('.json')]
    items.sort(reverse=True)
    return web.json_response({'items': items}, content_type='application/json')


def get_safe_snapshot_path(target):
    """
    Safely construct a snapshot file path, preventing path traversal attacks.
    """
    if '/' in target or '\\' in target or '..' in target or '\x00' in target:
        return None
    path = os.path.join(core.manager_snapshot_path, f"{target}.json")
    if os.path.dirname(os.path.abspath(path)) != os.path.abspath(core.manager_snapshot_path):
        return None
    return path


@routes.post("/snapshot/remove")
async def remove_snapshot(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE_OR_BELOW)
        return security_403_response()

    try:
        json_data = await request.json()
        target = json_data["target"]
        path = get_safe_snapshot_path(target)

        if path is None:
            logging.error(f"[ComfyUI-Manager] Invalid snapshot target: {target}")
            return web.Response(text="Invalid snapshot target", status=400)

        if os.path.exists(path):
            os.remove(path)

        return web.Response(status=200)
    except (KeyError, TypeError, ValueError):
        return web.Response(status=400, text="Invalid request body: expected JSON object with a 'target' field")
    except OSError as e:
        logging.error(f"[ComfyUI-Manager] Failed to remove the snapshot: {e}")
        return web.Response(status=400, text=e.strerror)


@routes.post("/snapshot/restore")
async def restore_snapshot(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    if not is_allowed_security_level('high'):
        logging.error(SECURITY_MESSAGE_NORMAL_MINUS)
        return security_403_response()

    try:
        json_data = await request.json()
        target = json_data["target"]
        path = get_safe_snapshot_path(target)

        if path is None:
            logging.error(f"[ComfyUI-Manager] Invalid snapshot target: {target}")
            return web.Response(text="Invalid snapshot target", status=400)

        if os.path.exists(path):
            if not os.path.exists(core.manager_startup_script_path):
                os.makedirs(core.manager_startup_script_path)

            target_path = os.path.join(core.manager_startup_script_path, "restore-snapshot.json")
            shutil.copy(path, target_path)

            logging.info(f"Snapshot restore scheduled: `{target}`")
            return web.Response(status=200)

        logging.error(f"Snapshot file not found: `{path}`")
        return web.Response(status=400, text="Snapshot file not found")
    except (KeyError, TypeError, ValueError):
        return web.Response(status=400, text="Invalid request body: expected JSON object with a 'target' field")
    except OSError as e:
        logging.error(f"[ComfyUI-Manager] Failed to restore the snapshot: {e}")
        return web.Response(status=400, text=e.strerror)


@routes.get("/snapshot/get_current")
async def get_current_snapshot_api(request):
    try:
        return web.json_response(await core.get_current_snapshot(), content_type='application/json')
    except:
        return web.Response(status=400)


@routes.post("/snapshot/save")
async def save_snapshot(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp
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
            response = urllib.request.urlopen(req, context=manager_util.ssl_context())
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


def copy_install(files, js_path_name=None):
    for url in files:
        if url.endswith("/"):
            url = url[:-1]
        try:
            filename = os.path.basename(url)
            if url.endswith(".py"):
                download_url(url, core.get_default_custom_nodes_path(), filename)
            else:
                path = os.path.join(core.js_path, js_path_name) if js_path_name is not None else core.js_path
                if not os.path.exists(path):
                    os.makedirs(path)
                download_url(url, path, filename)

        except Exception as e:
            logging.error(f"Install(copy) error: {url} / {e}")
            return False

    logging.info("Installation was successful.")
    return True


def copy_uninstall(files, js_path_name='.'):
    for url in files:
        if url.endswith("/"):
            url = url[:-1]
        dir_name = os.path.basename(url)
        base_path = core.get_default_custom_nodes_path() if url.endswith('.py') else os.path.join(core.js_path, js_path_name)
        file_path = os.path.join(base_path, dir_name)

        try:
            if os.path.exists(file_path):
                os.remove(file_path)
            elif os.path.exists(file_path + ".disabled"):
                os.remove(file_path + ".disabled")
        except Exception as e:
            logging.error(f"Uninstall(copy) error: {url} / {e}")
            return False

    logging.info("Uninstallation was successful.")
    return True


def copy_set_active(files, is_disable, js_path_name='.'):
    if is_disable:
        action_name = "Disable"
    else:
        action_name = "Enable"

    for url in files:
        if url.endswith("/"):
            url = url[:-1]
        dir_name = os.path.basename(url)
        base_path = core.get_default_custom_nodes_path() if url.endswith('.py') else os.path.join(core.js_path, js_path_name)
        file_path = os.path.join(base_path, dir_name)

        try:
            if is_disable:
                current_name = file_path
                new_name = file_path + ".disabled"
            else:
                current_name = file_path + ".disabled"
                new_name = file_path

            os.rename(current_name, new_name)

        except Exception as e:
            logging.error(f"{action_name}(copy) error: {url} / {e}")

            return False

    logging.info(f"{action_name} was successful.")
    return True


@routes.get("/customnode/versions/{node_name}")
async def get_cnr_versions(request):
    node_name = request.match_info.get("node_name", None)
    versions = core.cnr_utils.all_versions_of_node(node_name)

    if versions is not None:
        return web.json_response(versions, content_type='application/json')

    return web.Response(status=400)


@routes.get("/customnode/disabled_versions/{node_name}")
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


@routes.post("/customnode/import_fail_info")
async def import_fail_info(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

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


@routes.post("/manager/queue/reinstall")
async def reinstall_custom_node(request):
    return await _queue_node_install(request, "reinstall")


@routes.post("/manager/queue/reset")
async def reset_queue(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp
    global task_queue
    task_queue = queue.Queue()
    return web.Response(status=200)


@routes.get("/manager/queue/status")
async def queue_count(request):
    global task_queue

    with task_worker_lock:
        done_count = len(nodepack_result) + len(model_result)
        in_progress_count = len(tasks_in_progress)
        total_count = done_count + in_progress_count + task_queue.qsize()
        is_processing = task_worker_thread is not None and task_worker_thread.is_alive()

    return web.json_response({
        'total_count': total_count, 'done_count': done_count, 'in_progress_count': in_progress_count,
        'is_processing': is_processing})


@routes.post("/manager/queue/install")
async def install_custom_node(request):
    return await _queue_node_install(request, "install")


async def _queue_node_install(request, operation):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE_OR_BELOW)
        return security_403_response()

    json_data = await request.json()

    cnr_id = json_data.get('id')
    skip_post_install = False if operation == 'reinstall' else json_data.get('skip_post_install')

    if json_data['version'] != 'unknown' and json_data.get('selected_version') != 'unknown':
        if skip_post_install:
            if cnr_id in core.unified_manager.nightly_inactive_nodes or cnr_id in core.unified_manager.cnr_inactive_nodes:
                res = core.unified_manager.unified_enable(cnr_id)
                if not res.result:
                    logging.error(f"[ComfyUI-Manager] Failed to enable '{cnr_id}': {res.msg}")
                    return web.Response(status=400, text=res.msg)
                # Mirror the pair of events (in_progress then done) that the async
                # task_worker normally emits for queued operations. The in_progress
                # event is what sets item.restart=true on the client row so the
                # action cell re-renders as "Restart Required"; without it, the
                # "Enable" button remains visible after successful enable. The done
                # event drives the completion UI (toast, restart indicator, button
                # loading clear).
                ui_id = json_data.get('ui_id', cnr_id)
                PromptServer.instance.send_sync(
                    "cm-queue-status",
                    {'status': 'in_progress',
                     'target': ui_id,
                     'ui_target': 'nodepack_manager',
                     'restart_required': True,
                     'total_count': 1, 'done_count': 0})
                PromptServer.instance.send_sync(
                    "cm-queue-status",
                    {'status': 'done',
                     'nodepack_result': {ui_id: 'success'},
                     'model_result': {},
                     'restart_required': True,
                     'total_count': 1, 'done_count': 1})
                return web.Response(status=200)

    node_spec_str, nightly_url, refusal = await _install_target(json_data, skip_post_install)
    if refusal is not None:
        return refusal

    install_item = json_data.get('ui_id'), node_spec_str, json_data['channel'], json_data['mode'], skip_post_install, nightly_url
    task_queue.put((operation, install_item))

    return web.Response(status=200)


async def _install_target(json_data, skip_post_install):
    # CNR version status is checked by the worker before installation.
    risky_level = None
    cnr_id = json_data.get('id')

    git_url = None
    nightly_url = None

    selected_version = json_data.get('selected_version')
    if json_data['version'] != 'unknown' and selected_version != 'unknown':
        if selected_version is None and not skip_post_install:
            selected_version = 'latest'

        if selected_version != 'nightly':
            risky_level = 'low'
            node_spec_str = f"{cnr_id}@{selected_version}"
        else:
            node_spec_str = f"{cnr_id}@nightly"
            try:
                nightly_url = await core.unified_manager.get_git_install_url(cnr_id, 'nightly', json_data['channel'], json_data['mode'])
                git_url = [nightly_url]
            except core.InvalidChannel as e:
                logging.warning(f"[ComfyUI-Manager] {e.reason}")
                return None, None, web.Response(status=404, text=e.reason)
            except LookupError:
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

    if risky_level == 'high':
        # unknown-URL arm: governed by the dedicated flag predicate
        # (flag AND loopback, evaluated at request time). The loopback
        # term is load-bearing here — the 'middle' entry gate above has
        # no network-position term.
        if not is_dedicated_install_allowed(core.get_config()['allow_git_url_install'], args.listen):
            logging.error(SECURITY_MESSAGE_FLAG_GIT_URL.format(listen=args.listen))
            return None, None, web.Response(status=404, text="A security error has occurred. Please check the terminal logs")
    elif not is_allowed_security_level(risky_level):
        # 'block' arm stays an unconditional deny (is_allowed_security_level
        # returns False for 'block'); 'middle'/'low' arms unchanged.
        logging.error(SECURITY_MESSAGE_BLOCKED_RISK)
        return None, None, web.Response(status=404, text="A security error has occurred. Please check the terminal logs")

    return node_spec_str, nightly_url, None


@routes.post("/customnode/dependency_changes")
async def dependency_changes(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE_OR_BELOW)
        return security_403_response()

    json_data = await request.json()

    skip_post_install = json_data.get('skip_post_install')
    node_spec_str, nightly_url, refusal = await _install_target(json_data, skip_post_install)
    if refusal is not None:
        return refusal

    if skip_post_install:
        # such an install runs no pip command
        return web.json_response({'changes': [], 'not_checked': []})

    node_spec = core.unified_manager.resolve_node_spec(node_spec_str)
    if node_spec is None:
        return web.Response(status=422, text=f"Cannot resolve install target: '{node_spec_str}'")

    node_name, version_spec, _ = node_spec
    try:
        res = await core.unified_manager.dependency_changes(node_name, version_spec, json_data['channel'], json_data['mode'], repo_url=nightly_url)
    except manager_util.FlaggedInstallNotAllowed as e:
        return web.Response(status=400, text=str(e))
    if not res.result:
        return web.Response(status=422, text=res.msg)

    return web.json_response({'changes': res.items, 'not_checked': res.not_checked})


task_worker_thread:threading.Thread = None

@routes.post("/manager/queue/start")
async def queue_start(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp
    global nodepack_result
    global model_result
    global task_worker_thread

    if task_worker_thread is not None and task_worker_thread.is_alive():
        return web.Response(status=201) # already in-progress

    nodepack_result = {}
    model_result = {}

    task_worker_thread = threading.Thread(target=lambda: asyncio.run(task_worker()))
    task_worker_thread.start()

    return web.Response(status=200)


@routes.post("/manager/queue/fix")
async def fix_custom_node(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_GENERAL)
        return security_403_response()

    json_data = await request.json()

    node_id = json_data.get('id')
    node_ver = json_data['version']
    if node_ver != 'unknown':
        node_name = node_id
    else:
        # unknown
        node_name = core.unknown_node_id(json_data['files'][0])

    update_item = json_data.get('ui_id'), node_name, json_data['version']
    task_queue.put(("fix", update_item))

    return web.Response(status=200)


@routes.post("/customnode/install/git_url")
async def install_custom_node_git_url(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    if not is_dedicated_install_allowed(core.get_config()['allow_git_url_install'], args.listen):
        logging.error(SECURITY_MESSAGE_FLAG_GIT_URL.format(listen=args.listen))
        return security_403_response(flag_token='allow_git_url_install')

    # A malformed body, a missing 'url' or one that is not a string is a client
    # error (400), not a 500: don't let it bubble up as a server fault.
    try:
        json_data = await request.json()
        url = json_data['url']
    except (KeyError, TypeError, ValueError):
        url = None
    if not isinstance(url, str):
        return web.Response(status=400, text="Invalid request body: expected JSON object with a 'url' field")
    res = await core.gitclone_install(url)

    if res.action == 'skip':
        logging.info(f"\nAlready installed: '{res.target}'")
        return web.json_response({'changed': False})
    elif res.result:
        logging.info("\nAfter restarting ComfyUI, please refresh the browser.")
        return web.Response(status=200)

    logging.error(res.msg)
    return web.Response(status=400, text=res.reason)


@routes.post("/customnode/install/pip")
async def install_custom_node_pip(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    if not is_dedicated_install_allowed(core.get_config()['allow_pip_install'], args.listen):
        logging.error(SECURITY_MESSAGE_FLAG_PIP.format(listen=args.listen))
        return security_403_response(flag_token='allow_pip_install')

    try:
        json_data = await request.json()
        packages = json_data['packages']
    except (KeyError, TypeError, ValueError):
        packages = None
    if not isinstance(packages, str):
        return web.Response(status=400, text="Invalid request body: expected JSON object with a 'packages' field")
    core.pip_install(packages.split(' '))

    return web.Response(status=200)


@routes.post("/manager/queue/uninstall")
async def uninstall_custom_node(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE_OR_BELOW)
        return security_403_response()

    json_data = await request.json()

    node_id = json_data.get('id')
    if json_data['version'] != 'unknown':
        is_unknown = False
        node_name = node_id
    else:
        # unknown
        is_unknown = True
        node_name = core.unknown_node_id(json_data['files'][0])

    uninstall_item = json_data.get('ui_id'), node_name, is_unknown
    task_queue.put(("uninstall", uninstall_item))

    return web.Response(status=200)


@routes.post("/manager/queue/update")
async def update_custom_node(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE_OR_BELOW)
        return security_403_response()

    json_data = await request.json()

    node_id = json_data.get('id')
    if json_data['version'] != 'unknown':
        node_name = node_id
    else:
        # unknown
        node_name = core.unknown_node_id(json_data['files'][0])

    update_item = json_data.get('ui_id'), node_name, json_data['version']
    task_queue.put(("update", update_item))

    return web.Response(status=200)


@routes.post("/manager/queue/update_comfyui")
async def update_comfyui(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp
    is_stable = core.get_config()['update_policy'] != 'nightly-comfyui'
    task_queue.put(("update-comfyui", ('comfyui', is_stable)))
    return web.Response(status=200)


@routes.get("/comfyui_manager/comfyui_versions")
async def comfyui_versions(request):
    try:
        repo = git.Repo(core.comfy_path)
        try:
            repo.remote(core.get_remote_name(repo)).fetch()
        except (ValueError, git.GitCommandError) as e:
            logging.error(f"[ComfyUI-Manager] Failed to fetch ComfyUI: {core.failure_reason(e)}")
        res, current, latest = core.get_comfyui_versions(repo)
        return web.json_response({'versions': res, 'current': current}, status=200, content_type='application/json')
    except Exception as e:
        logging.error(f"ComfyUI update fail: {e}")

    return web.Response(status=400)


@routes.post("/comfyui_manager/comfyui_switch_version")
async def comfyui_switch_version(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    try:
        json_data = await request.json()
        if "ver" in json_data:
            if core.is_comfyui_downgrade(json_data['ver']) and not is_allowed_security_level('high'):
                logging.error(SECURITY_MESSAGE_NORMAL_MINUS)
                return security_403_response()

            core.switch_comfyui(json_data['ver'])

        return web.Response(status=200)
    except Exception as e:
        logging.error(f"ComfyUI update fail: {e}")

    return web.Response(status=400)


@routes.post("/manager/queue/disable")
async def disable_node(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    json_data = await request.json()

    node_id = json_data.get('id')
    if json_data['version'] != 'unknown':
        is_unknown = False
        node_name = node_id
    else:
        # unknown
        is_unknown = True
        node_name = core.unknown_node_id(json_data['files'][0])

    update_item = json_data.get('ui_id'), node_name, is_unknown
    task_queue.put(("disable", update_item))

    return web.Response(status=200)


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


@routes.post("/manager/queue/install_model")
async def install_model(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    json_data = await request.json()

    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE_OR_BELOW)
        return security_403_response()

    # validate request
    if not await check_whitelist_for_model(json_data):
        logging.error(f"[ComfyUI-Manager] Invalid model install request is detected: {json_data}")
        return web.Response(status=400, text="Invalid model install request is detected")

    if not json_data['filename'].endswith('.safetensors') and not is_allowed_security_level('high'):
        models_json = await core.get_data_by_mode('cache', 'model-list.json', 'default')

        is_belongs_to_whitelist = False
        for x in models_json['models']:
            if x.get('url') == json_data['url']:
                is_belongs_to_whitelist = True
                break

        if not is_belongs_to_whitelist:
            logging.error(SECURITY_MESSAGE_NORMAL_MINUS_MODEL)
            return security_403_response()

    install_item = json_data.get('ui_id'), json_data
    task_queue.put(("install-model", install_item))

    return web.Response(status=200)


@routes.get("/manager/preview_method")
async def get_preview_method(request):
    if COMFYUI_HAS_PER_QUEUE_PREVIEW:
        return web.Response(text="DISABLED", status=200)
    return web.Response(text=core.manager_funcs.get_current_preview_method(), status=200)


@routes.post("/manager/preview_method")
async def set_preview_method_handler(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    if COMFYUI_HAS_PER_QUEUE_PREVIEW:
        return web.Response(text="DISABLED", status=403)

    json_data = await request.json()
    set_preview_method(json_data['value'])
    core.write_config()
    return web.Response(status=200)


@routes.get("/manager/db_mode")
async def get_db_mode(request):
    return web.Response(text=core.get_config()['db_mode'], status=200)


@routes.post("/manager/db_mode")
async def set_db_mode_handler(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    json_data = await request.json()
    try:
        set_db_mode(json_data['value'])
    except (KeyError, TypeError):
        return web.Response(status=400, text='Invalid request')
    except ValueError as e:
        return web.Response(status=400, text=str(e))
    core.write_config()
    return web.Response(status=200)


@routes.get("/manager/policy/component")
async def get_component_policy(request):
    return web.Response(text=core.get_config()['component_policy'], status=200)


@routes.post("/manager/policy/component")
async def set_component_policy_handler(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    json_data = await request.json()
    try:
        set_component_policy(json_data['value'])
    except (KeyError, TypeError):
        return web.Response(status=400, text='Invalid request')
    except ValueError as e:
        return web.Response(status=400, text=str(e))
    core.write_config()
    return web.Response(status=200)


@routes.get("/manager/policy/update")
async def get_update_policy(request):
    return web.Response(text=core.get_config()['update_policy'], status=200)


@routes.post("/manager/policy/update")
async def set_update_policy_handler(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    json_data = await request.json()
    try:
        set_update_policy(json_data['value'])
    except (KeyError, TypeError):
        return web.Response(status=400, text='Invalid request')
    except ValueError as e:
        return web.Response(status=400, text=str(e))
    core.write_config()
    return web.Response(status=200)


@routes.get("/manager/policy/dependency")
async def get_dependency_policy(request):
    return web.Response(text=core.get_config()['dependency_policy'], status=200)


@routes.post("/manager/policy/dependency")
async def set_dependency_policy_handler(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    json_data = await request.json()
    try:
        set_dependency_policy(json_data['value'])
    except (KeyError, TypeError):
        return web.Response(status=400, text='Invalid request')
    except ValueError as e:
        return web.Response(status=400, text=str(e))
    core.write_config()
    return web.Response(status=200)


@routes.get("/manager/channel_url_list")
async def get_channel_url_list(request):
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


@routes.post("/manager/channel_url_list")
async def set_channel_url_list(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    json_data = await request.json()
    channels = core.get_channel_dict()
    channel_url = channels.get(json_data['value'])
    if channel_url is not None:
        core.get_config()['channel_url'] = channel_url
        core.write_config()
    return web.Response(status=200)


@routes.get("/manager/notice")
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
                        # Sanitize remote HTML before appending Manager's version text.
                        markdown_content = manager_util.sanitize_html_fragment(match.group(1))
                        version_tag = os.environ.get('__COMFYUI_DESKTOP_VERSION__')
                        if version_tag is not None:
                            markdown_content += f"<HR>ComfyUI: {version_tag} [Desktop]"
                        else:
                            version_tag = core.get_comfyui_tag()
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
                                    if _comfyui_git_dir_hint(core.comfy_path):
                                        message = "Manager could not read the revision of your ComfyUI. Please check the terminal logs."
                                    else:
                                        message = "Your ComfyUI isn't git repo."
                                    markdown_content = f'<P style="text-align: center; color:red; background-color:white; font-weight:bold">{message}</P>' + markdown_content
                                elif core.comfy_ui_required_commit_datetime.date() > core.comfy_ui_commit_datetime.date():
                                    markdown_content = '<P style="text-align: center; color:red; background-color:white; font-weight:bold">Your ComfyUI is too OUTDATED!!!</P>' + markdown_content
                        except:
                            pass

                        # Prepend startup notices from manager_migration
                        for message, level in reversed(manager_migration.startup_notices):
                            if level == 'error':
                                style = 'color:red; background-color:white; font-weight:bold'
                            elif level == 'warning':
                                style = 'color:orange; background-color:white; font-weight:bold'
                            else:
                                style = 'color:blue; background-color:white'
                            markdown_content = f'<P style="{style}">{message}</P>' + markdown_content

                        return web.Response(text=markdown_content, status=200)
                    else:
                        return web.Response(text="Unable to retrieve Notice", status=200)
                else:
                    return web.Response(text="Unable to retrieve Notice", status=200)
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        logging.warning(f"[ComfyUI-Manager] Unable to retrieve Notice: {type(e).__name__}: {e}")
        return web.Response(text="Unable to retrieve Notice", status=200)


@routes.get("/manager/startup_alerts")
async def get_startup_alerts(request):
    """Return startup alerts for customAlert display on page load.

    Returns JSON array of alerts that should be shown to user immediately.
    All startup notices (error, warning, info) are returned.
    """
    alerts = []

    # Return all startup notices for alert display
    for message, level in manager_migration.startup_notices:
        # Convert HTML BR to newlines for customAlert
        text = message.replace('<BR>', '\n').replace('<br>', '\n')
        # Add [ComfyUI-Manager] prefix for customAlert (notice board shows in Manager UI anyway)
        text = text.replace('[Security Alert]', '[ComfyUI-Manager] Security Alert:')
        text = text.replace('[MIGRATION]', '[ComfyUI-Manager] Migration:')
        alerts.append({
            'message': text,
            'level': level
        })

    return web.json_response(alerts)


boot_id = uuid.uuid4().hex


@routes.get("/manager/boot_id")
async def get_boot_id(request):
    return web.Response(text=boot_id, status=200)


@routes.post("/manager/reboot")
def restart(self):
    resp = _reject_non_json_content_type(self)
    if resp is not None:
        return resp
    if not is_allowed_security_level('middle'):
        logging.error(SECURITY_MESSAGE_MIDDLE_OR_BELOW)
        return security_403_response()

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


@routes.post("/manager/component/save")
async def save_component(request):
    resp = _reject_non_json_content_type(request)
    if resp is not None:
        return resp

    try:
        data = await request.json()
        name = data['name']
        workflow = data['workflow']

        if not os.path.exists(core.manager_components_path):
            os.mkdir(core.manager_components_path)

        if 'packname' in workflow and workflow['packname'] != '':
            sanitized_name = manager_util.sanitize_filename(workflow['packname']) + '.pack'
        else:
            sanitized_name = manager_util.sanitize_filename(name) + '.json'

        filepath = os.path.join(core.manager_components_path, sanitized_name)
        components = {}
        if os.path.exists(filepath):
            with open(filepath) as f:
                components = json.load(f)

        components[name] = workflow

        with open(filepath, 'w') as f:
            json.dump(components, f, indent=4, sort_keys=True)
        return web.Response(text=filepath, status=200)
    except:
        return web.Response(status=400)


@routes.post("/manager/component/loads")
async def load_components(request):
    if os.path.exists(core.manager_components_path):
        try:
            json_files = [f for f in os.listdir(core.manager_components_path) if f.endswith('.json')]
            pack_files = [f for f in os.listdir(core.manager_components_path) if f.endswith('.pack')]

            components = {}
            for json_file in json_files + pack_files:
                file_path = os.path.join(core.manager_components_path, json_file)
                with open(file_path, 'r') as file:
                    try:
                        # When there is a conflict between the .pack and the .json, the pack takes precedence and overrides.
                        components.update(json.load(file))
                    except json.JSONDecodeError as e:
                        logging.error(f"[ComfyUI-Manager] Error decoding component file in file {json_file}: {e}")

            return web.json_response(components)
        except Exception as e:
            logging.error(f"[ComfyUI-Manager] failed to load components\n{e}")
            return web.Response(status=400)
    else:
        return web.json_response({})


@routes.get("/manager/version")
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


COMFYUI_UPDATE_HANDLERS = {update_comfyui, queue_start, reset_queue, queue_count, get_version, get_notice, get_startup_alerts, get_boot_id}


@web.middleware
async def serve_only_comfyui_update(request, handler):
    matched = request.match_info.handler
    if matched.__module__ in ('manager_server', 'share_3rdparty') and matched not in COMFYUI_UPDATE_HANDLERS:
        return security_403_response()

    return await handler(request)


if manager_migration.has_system_user_api():
    threading.Thread(target=lambda: asyncio.run(default_cache_update())).start()
else:
    PromptServer.instance.app.middlewares.append(serve_only_comfyui_update)

if not os.path.exists(core.manager_config_path):
    core.get_config()
    core.write_config()


cm_global.register_extension('ComfyUI-Manager',
                             {'version': core.version,
                                 'name': 'ComfyUI Manager',
                                 'nodes': {},
                                 'description': 'This extension provides the ability to manage nodepacks in ComfyUI.', })


