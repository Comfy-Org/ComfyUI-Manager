import os
import sys
import tempfile
import traceback
import json
import asyncio
import concurrent
import threading
from typing import Optional

import typer
import rich
import git
from typing_extensions import List, Annotated
import re
import importlib


# read env vars
# COMFYUI_FOLDERS_BASE_PATH is not required in cm-cli.py
# `comfy_path` should be resolved before importing manager_core

comfy_path = os.environ.get('COMFYUI_PATH')

if comfy_path is None:
    rich.print("[bold red]cm-cli: environment variable 'COMFYUI_PATH' is not specified.[/bold red]")
    exit(-1)

sys.path.append(comfy_path)

if not os.path.exists(os.path.join(comfy_path, 'folder_paths.py')):
    rich.print("[bold red]cm-cli: '{comfy_path}' is not a valid 'COMFYUI_PATH' location.[/bold red]")
    exit(-1)


import utils.extra_config
from comfyui_manager.common.git_compat import setup_git_environment
from comfyui_manager.common import manager_util
from comfyui_manager.common import cm_global
from comfyui_manager.legacy import manager_core as core
from comfyui_manager.glob import manager_core as glob_core
from comfyui_manager.common import context
from comfyui_manager.legacy.manager_core import unified_manager
from comfyui_manager.common import cnr_utils
from comfyui_manager.common import git_utils
from comfyui_manager.common import reserved_actions

print = core.print

comfyui_manager_path = os.path.abspath(os.path.dirname(__file__))

cm_global.pip_blacklist = {'torch', 'torchaudio', 'torchsde', 'torchvision'}
cm_global.pip_downgrade_blacklist = ['torch', 'torchaudio', 'torchsde', 'torchvision', 'transformers', 'safetensors', 'kornia']

cm_global.pip_overrides = {}

if os.path.exists(os.path.join(manager_util.comfyui_manager_path, "pip_overrides.json")):
    with open(os.path.join(manager_util.comfyui_manager_path, "pip_overrides.json"), 'r', encoding="UTF-8", errors="ignore") as json_file:
        cm_global.pip_overrides = json.load(json_file)


if os.path.exists(os.path.join(manager_util.comfyui_manager_path, "pip_blacklist.list")):
    with open(os.path.join(manager_util.comfyui_manager_path, "pip_blacklist.list"), 'r', encoding="UTF-8", errors="ignore") as f:
        for x in f.readlines():
            y = x.strip()
            if y != '':
                cm_global.pip_blacklist.add(y)


def check_comfyui_hash():
    try:
        from comfyui_manager.common.git_compat import open_repo
        with open_repo(comfy_path) as repo:
            core.comfy_ui_revision = repo.iter_commits_count()
            core.comfy_ui_commit_datetime = repo.head_commit_datetime
    except Exception:
        print('INFO: Frozen ComfyUI mode.', style='bold yellow')
        core.comfy_ui_revision = 0
        core.comfy_ui_commit_datetime = 0

    cm_global.variables['comfyui.revision'] = core.comfy_ui_revision


check_comfyui_hash()  # This is a preparation step for manager_core


def read_downgrade_blacklist():
    try:
        import configparser
        config = configparser.ConfigParser(strict=False, interpolation=None)
        config.read(context.manager_config_path)
        default_conf = config['default']

        if 'downgrade_blacklist' in default_conf:
            items = default_conf['downgrade_blacklist'].split(',')
            items = [x.strip() for x in items if x != '']
            cm_global.pip_downgrade_blacklist += items
            cm_global.pip_downgrade_blacklist = list(set(cm_global.pip_downgrade_blacklist))
    except Exception:
        pass


read_downgrade_blacklist()  # This is a preparation step for manager_core


class Ctx:
    folder_paths = None
    
    def __init__(self):
        self.channel = 'default'
        self.no_deps = False
        self.mode = 'cache'
        self.user_directory = None
        self.custom_nodes_paths = [os.path.join(context.comfy_base_path, 'custom_nodes')]
        self.manager_files_directory = os.path.dirname(__file__)
        
        if Ctx.folder_paths is None:
            try:
                Ctx.folder_paths = importlib.import_module('folder_paths')
            except ImportError:
                print("Warning: Unable to import folder_paths module")

    def set_channel_mode(self, channel, mode):
        if mode is not None:
            self.mode = mode

        valid_modes = ["remote", "local", "cache"]
        if mode and mode.lower() not in valid_modes:
            typer.echo(
                f"Invalid mode: {mode}. Allowed modes are 'remote', 'local', 'cache'.",
                err=True,
            )
            exit(1)

        if channel is not None:
            self.channel = channel

        asyncio.run(unified_manager.reload(cache_mode=self.mode, dont_wait=False))
        asyncio.run(unified_manager.load_nightly(self.channel, self.mode))

    def set_no_deps(self, no_deps):
        self.no_deps = no_deps

    def set_user_directory(self, user_directory):
        if user_directory is not None:
            extra_model_paths_yaml = os.path.join(user_directory, 'extra_model_paths.yaml')
            if os.path.exists(extra_model_paths_yaml):
                utils.extra_config.load_extra_path_config(extra_model_paths_yaml)

            context.update_user_directory(user_directory)

            if os.path.exists(context.manager_pip_overrides_path):
                with open(context.manager_pip_overrides_path, 'r', encoding="UTF-8", errors="ignore") as json_file:
                    cm_global.pip_overrides = json.load(json_file)

            if os.path.exists(context.manager_pip_blacklist_path):
                with open(context.manager_pip_blacklist_path, 'r', encoding="UTF-8", errors="ignore") as f:
                    for x in f.readlines():
                        y = x.strip()
                        if y != '':
                            cm_global.pip_blacklist.add(y)

        setup_git_environment(core.get_config()['git_exe'])

    def update_custom_nodes_dir(self, *target_dirs):
        import folder_paths
        a, b = folder_paths.folder_names_and_paths['custom_nodes']
        folder_paths.folder_names_and_paths['custom_nodes'] = [os.path.abspath(x) for x in target_dirs], set()

    @staticmethod
    def get_startup_scripts_path():
        return os.path.join(context.manager_startup_script_path, "install-scripts.txt")

    @staticmethod
    def get_restore_snapshot_path():
        return os.path.join(context.manager_startup_script_path, "restore-snapshot.json")

    @staticmethod
    def get_snapshot_path():
        return context.manager_snapshot_path

    @staticmethod
    def get_custom_nodes_paths():
        if Ctx.folder_paths is None:
            print("Error: folder_paths module is not available")
            return []
        return Ctx.folder_paths.get_folder_paths('custom_nodes')


cmd_ctx = Ctx()


class NodeInstallError(Exception):
    """Raised when a node installation fails and the caller requested failure propagation."""
    pass


def install_node(node_spec_str, is_all=False, cnt_msg='', **kwargs):
    raise_on_fail = kwargs.get('raise_on_fail', False)

    if glob_core.is_valid_url(node_spec_str):
        # install via urls
        res = asyncio.run(glob_core.gitclone_install(node_spec_str, no_deps=cmd_ctx.no_deps))
        node_spec_str = git_utils.url_without_credentials(node_spec_str)
        if not res.result:
            print(res.msg)
            print(f"ERROR: An error occurred while installing '{node_spec_str}'.", style="bold red")
            if raise_on_fail:
                raise NodeInstallError(node_spec_str)
        else:
            print(f"{cnt_msg} [INSTALLED] {node_spec_str:50}")
    else:
        node_spec = unified_manager.resolve_node_spec(node_spec_str)

        if node_spec is None:
            return

        node_name, version_spec, is_specified = node_spec

        # NOTE: install node doesn't allow update if version is not specified
        if not is_specified:
            version_spec = None

        res = asyncio.run(unified_manager.install_by_id(node_name, version_spec, cmd_ctx.channel, cmd_ctx.mode, no_deps=cmd_ctx.no_deps))

        if res.action == 'skip':
            print(f"{cnt_msg} [   SKIP  ] {node_name:50} => Already installed")
        elif res.action == 'enable' and res.result:
            print(f"{cnt_msg} [ ENABLED ] {node_name:50}")
        elif res.action == 'install-git' and res.target == 'nightly':
            print(f"{cnt_msg} [INSTALLED] {node_name:50}[NIGHTLY]")
        elif res.action == 'install-git' and res.target == 'unknown':
            print(f"{cnt_msg} [INSTALLED] {node_name:50}[UNKNOWN]")
        elif res.action == 'install-cnr' and res.result:
            print(f"{cnt_msg} [INSTALLED] {node_name:50}[{res.target}]")
        elif res.action == 'switch-cnr' and res.result:
            print(f"{cnt_msg} [INSTALLED] {node_name:50}[{res.target}]")
        elif (res.action == 'switch-cnr' or res.action == 'install-cnr') and not res.result and node_name in unified_manager.cnr_map:
            print(f"\nAvailable version of '{node_name}'")
            show_versions(node_name)
            print("")
        else:
            print(f"ERROR: An error occurred while installing '{node_name}'.\n{res.msg}", style="bold red")
            if raise_on_fail:
                raise NodeInstallError(node_name)


def reinstall_node(node_spec_str, is_all=False, cnt_msg=''):
    repo_url = None
    if core.is_valid_url(node_spec_str):
        # URL-based: resolve_node_spec returns the full URL as node_name,
        # but internal dicts are keyed by repo basename or cnr_id.
        url = node_spec_str.rstrip('/')
        cnr = unified_manager.get_cnr_by_repo(url)
        if cnr:
            node_name, version_spec = cnr['id'], 'nightly'
        else:
            node_name, version_spec, repo_url = core.unknown_node_id(url), 'unknown', url
    else:
        node_name, version_spec, is_specified = unified_manager.resolve_node_spec(node_spec_str)
        if not is_specified:
            for guess_mode in ('active', 'inactive'):
                installed = unified_manager.resolve_unspecified_version(node_name, guess_mode=guess_mode)
                if installed not in (None, 'unknown'):
                    version_spec = installed
                    break

    res = asyncio.run(unified_manager.reinstall_by_id(node_name, version_spec, cmd_ctx.channel, cmd_ctx.mode,
                                                      no_deps=cmd_ctx.no_deps, repo_url=repo_url))
    if res.action == 'skip':
        print(f"{cnt_msg} [   SKIP  ] {node_name:50} => Already installed")
        return
    if not res.result:
        print(f"ERROR: An error occurred while reinstalling '{node_name}'.\n{res.msg}", style="bold red")
        raise NodeInstallError(node_name)

    target = res.target.upper() if res.target in ('nightly', 'unknown') else res.target
    print(f"{cnt_msg} [REINSTALLED] {node_name:50}[{target}]")


def fix_node(node_spec_str, is_all=False, cnt_msg='', fixed=None):
    node_spec = unified_manager.resolve_node_spec(node_spec_str, guess_mode='active')

    if node_spec is None:
        if unified_manager.resolve_node_spec(node_spec_str, guess_mode='inactive') is not None:
            print(f"{cnt_msg} [  SKIPPED  ]: {node_spec_str:50} => Disabled")
        else:
            print(f"{cnt_msg} [  SKIPPED  ]: {node_spec_str:50} => Not installed")

        return

    node_name, version_spec, _ = node_spec

    print(f"{cnt_msg} [   FIXING  ]: {node_name:50}[{version_spec}]")
    res = unified_manager.unified_fix(node_name, version_spec, no_deps=cmd_ctx.no_deps, fixed=fixed)

    if not res.result:
        print(f"ERROR: {res.msg}", style="bold red")


def uninstall_node(node_spec_str: str, is_all: bool = False, cnt_msg: str = ''):
    spec = node_spec_str.split('@')
    if len(spec) == 2 and spec[1] == 'unknown':
        node_name = spec[0]
        is_unknown = True
    else:
        node_name = spec[0]
        is_unknown = False

    res = unified_manager.unified_uninstall(node_name, is_unknown)
    if len(spec) == 1 and res.action == 'skip' and not is_unknown:
        res = unified_manager.unified_uninstall(node_name, True)

    if res.action == 'skip':
        print(f"{cnt_msg} [  SKIPPED  ]: {node_name:50} => Not installed")

    elif res.result:
        print(f"{cnt_msg} [UNINSTALLED] {node_name:50}")
    else:
        print(f"ERROR: An error occurred while uninstalling '{node_name}'.\n{res.msg}")


def update_node(node_spec_str, is_all=False, cnt_msg=''):
    node_spec = unified_manager.resolve_node_spec(node_spec_str, 'active')

    if node_spec is None:
        if unified_manager.resolve_node_spec(node_spec_str, 'inactive'):
            print(f"{cnt_msg} [  SKIPPED  ]: {node_spec_str:50} => Disabled")
        else:
            print(f"{cnt_msg} [  SKIPPED  ]: {node_spec_str:50} => Not installed")
        return None

    node_name, version_spec, _ = node_spec

    res = unified_manager.unified_update(node_name, version_spec, no_deps=cmd_ctx.no_deps, return_postinstall=True)

    if not res.result:
        print(f"ERROR: An error occurred while updating '{node_name}'.")
    elif res.action == 'skip':
        print(f"{cnt_msg} [  SKIPPED  ]: {node_name:50} => {res.msg}")
    else:
        print(f"{cnt_msg} [  UPDATED  ]: {node_name:50} => ({version_spec} -> {res.target})")

    return res.with_target(f'{node_name}@{res.target}')


def update_parallel(nodes):
    is_all = False
    if 'all' in nodes:
        is_all = True
        nodes = []
        for x in unified_manager.active_nodes.keys():
            nodes.append(x)
        for k, v in unified_manager.unknown_active_nodes.items():
            if v[1] not in unified_manager.invalid_installations:
                nodes.append(k+"@unknown")
    else:
        nodes = [x for x in nodes if x.lower() not in ['comfy', 'comfyui']]

    total = len(nodes)

    lock = threading.Lock()
    processed = []

    i = 0

    def process_custom_node(x):
        nonlocal i
        nonlocal processed

        with lock:
            i += 1

        try:
            res = update_node(x, is_all=is_all, cnt_msg=f'{i}/{total}')
            with lock:
                processed.append(res)
        except Exception as e:
            print(f"ERROR: {e}")
            traceback.print_exc()

    with concurrent.futures.ThreadPoolExecutor(4) as executor:
        for item in nodes:
            executor.submit(process_custom_node, item)

    i = 1
    for res in processed:
        if res is not None:
            print(f"[{i}/{total}] Post update: {res.target}")
            if res.postinstall is not None:
                res.postinstall()
        i += 1


def update_comfyui():
    try:
        res = core.update_path(comfy_path)
    except (ValueError, git.GitCommandError) as e:
        print(f"Updating ComfyUI has failed: {core.failure_reason(e)}")
        return

    if res == 'updated':
        failed = core.install_comfyui_requirements(core.comfyui_requirements_to_install())
        if failed:
            print(f"ComfyUI is updated, but these of its requirements could not be installed: {', '.join(failed)}")
        else:
            print("ComfyUI is updated.")
    else:
        print("ComfyUI is already up to date.")


def enable_node(node_spec_str, is_all=False, cnt_msg=''):
    active = unified_manager.resolve_node_spec(node_spec_str, guess_mode='active')
    node_spec = active or unified_manager.resolve_node_spec(node_spec_str, guess_mode='inactive')

    if node_spec is None:
        print(f"{cnt_msg} [  SKIP ] {node_spec_str:50} => Not found")
        return

    node_name, version_spec, _ = node_spec

    if active is not None and 'comfyui-manager' in node_name.lower():
        print(f"{cnt_msg} [  SKIP ] {node_spec_str:50} => Already enabled")
        return

    res = unified_manager.unified_enable(node_name, version_spec)

    if res.action == 'skip':
        print(f"{cnt_msg} [  SKIP ] {node_spec_str:50} => {res.msg}")
    elif res.result:
        print(f"{cnt_msg} [ENABLED] {node_name:50}")
    else:
        print(f"{cnt_msg} [  FAIL ] {node_name:50} => {res.msg}")


def disable_node(node_spec_str: str, is_all=False, cnt_msg=''):
    if 'comfyui-manager' in node_spec_str.lower():
        print(f"{cnt_msg} [  SKIP  ] {node_spec_str:50} => Not disabled: its name has 'comfyui-manager'")
        return

    node_spec = unified_manager.resolve_node_spec(node_spec_str, guess_mode='active') or unified_manager.resolve_node_spec(node_spec_str, guess_mode='inactive')

    if node_spec is None:
        print(f"{cnt_msg} [  SKIP  ] {node_spec_str:50} => Not found")
        return

    node_name, version_spec, _ = node_spec

    res = unified_manager.unified_disable(node_name, version_spec == 'unknown', version_spec)

    if res.action == 'skip':
        print(f"{cnt_msg} [  SKIP  ] {node_spec_str:50} => {res.msg}")
    elif res.result:
        print(f"{cnt_msg} [DISABLED] {node_name:50}")
    else:
        print(f"{cnt_msg} [  FAIL  ] {node_name:50} => {res.msg}")


def show_list(kind, simple=False):
    try:
        custom_nodes = asyncio.run(unified_manager.get_custom_nodes(channel=cmd_ctx.channel, mode=cmd_ctx.mode))
    except core.InvalidChannel as e:
        print(f"ERROR: {e.reason}", style="bold red")
        raise typer.Exit(code=1)

    # collect not-installed unknown nodes
    not_installed_unknown_nodes = []
    repo_unknown = {}

    for k, v in custom_nodes.items():
        if 'cnr_latest' not in v:
            if len(v['files']) == 1:
                repo_url = v['files'][0]
                node_name = repo_url.split('/')[-1]
                if node_name not in unified_manager.unknown_inactive_nodes and node_name not in unified_manager.unknown_active_nodes:
                    not_installed_unknown_nodes.append(v)
                else:
                    repo_unknown[node_name] = v

    processed = {}
    unknown_processed = []

    flag = kind in ['all', 'cnr', 'installed', 'enabled']
    for k, v in unified_manager.active_nodes.items():
        if flag:
            cnr = unified_manager.cnr_map.get(k)
            if cnr:
                processed[k] = "[    ENABLED    ] ", cnr['name'], k, cnr['publisher']['name'], v[0]
            else:
                processed[k] = None
        else:
            processed[k] = None

    if flag and kind != 'cnr':
        for k, v in unified_manager.unknown_active_nodes.items():
            item = repo_unknown.get(k, {'title': k, 'author': 'N/A'})
            log_item = "[    ENABLED    ] ", item['title'], k, item['author']
            unknown_processed.append(log_item)

    flag = kind in ['all', 'cnr', 'installed', 'disabled']
    for k, v in unified_manager.cnr_inactive_nodes.items():
        if k in processed:
            continue

        if flag:
            cnr = unified_manager.cnr_map.get(k)  # NOTE: can this be None if removed from CNR after installed
            if cnr:
                processed[k] = "[    DISABLED   ] ", cnr['name'], k, cnr['publisher']['name'], ", ".join(list(v.keys()))
            else:
                processed[k] = None
        else:
            processed[k] = None

    for k, v in unified_manager.nightly_inactive_nodes.items():
        if k in processed:
            continue

        if flag:
            cnr = unified_manager.cnr_map.get(k)
            if cnr:
                processed[k] = "[    DISABLED   ] ", cnr['name'], k, cnr['publisher']['name'], 'nightly'
            else:
                processed[k] = None
        else:
            processed[k] = None

    if flag and kind != 'cnr':
        for k, v in unified_manager.unknown_inactive_nodes.items():
            item = repo_unknown.get(k, {'title': k, 'author': 'N/A'})
            log_item = "[    DISABLED   ] ", item['title'], k, item['author']
            unknown_processed.append(log_item)

    flag = kind in ['all', 'cnr', 'not-installed']
    for k, v in unified_manager.cnr_map.items():
        if k in processed:
            continue

        if flag:
            cnr = unified_manager.cnr_map.get(k)
            if cnr:
                ver_spec = v['latest_version']['version'] if 'latest_version' in v else '0.0.0'
                processed[k] = "[ NOT INSTALLED ] ", cnr['name'], k, cnr['publisher']['name'], ver_spec
            else:
                processed[k] = None
        else:
            processed[k] = None

    if flag and kind != 'cnr':
        for x in not_installed_unknown_nodes:
            if len(x['files']) == 1:
                node_id = os.path.basename(x['files'][0])
                log_item = "[ NOT INSTALLED ] ", x['title'], node_id, x['author']
                unknown_processed.append(log_item)

    for x in processed.values():
        if x is None:
            continue

        prefix, title, short_id, author, ver_spec = x
        if simple:
            print(title+'@'+ver_spec)
        else:
            print(f"{prefix} {title:50} {short_id:30} (author: {author:20}) [{ver_spec}]")

    for x in unknown_processed:
        prefix, title, short_id, author = x
        if simple:
            print(title+'@unknown')
        else:
            print(f"{prefix} {title:50} {short_id:30} (author: {author:20}) [UNKNOWN]")


def show_snapshot(simple_mode=False):
    json_obj = asyncio.run(core.get_current_snapshot())

    if simple_mode:
        core.print(f"[{json_obj['comfyui']}] comfyui")
        for k, v in json_obj['git_custom_nodes'].items():
            core.print(f"[{v['hash']}] {k}")
        for v in json_obj['file_custom_nodes']:
            core.print(f"[                   N/A                  ] {v['filename']}")

    else:
        formatted_json = json.dumps(json_obj, ensure_ascii=False, indent=4)
        core.print(formatted_json)


def show_snapshot_list(simple_mode=False):
    snapshot_path = cmd_ctx.get_snapshot_path()

    files = os.listdir(snapshot_path)
    json_files = [x for x in files if x.endswith('.json')]
    for x in sorted(json_files):
        print(x)


def cancel():
    if os.path.exists(cmd_ctx.get_startup_scripts_path()):
        os.remove(cmd_ctx.get_startup_scripts_path())

    if os.path.exists(cmd_ctx.get_restore_snapshot_path()):
        os.remove(cmd_ctx.get_restore_snapshot_path())

    if os.path.exists(reserved_actions.file_path()):
        os.remove(reserved_actions.file_path())


async def auto_save_snapshot():
    path = await core.save_snapshot_with_postfix('cli-autosave')
    print(f"Current snapshot is saved as `{path}`")


def get_all_installed_node_specs():
    res = []
    processed = set()
    for k, v in unified_manager.active_nodes.items():
        node_spec_str = f"{k}@{v[0]}"
        res.append(node_spec_str)
        processed.add(k)

    for k in unified_manager.cnr_inactive_nodes.keys():
        if k in processed:
            continue

        latest = unified_manager.get_from_cnr_inactive_nodes(k)
        if latest is not None:
            node_spec_str = f"{k}@{str(latest[0])}"
            res.append(node_spec_str)

    for k in unified_manager.nightly_inactive_nodes.keys():
        if k in processed:
            continue

        node_spec_str = f"{k}@nightly"
        res.append(node_spec_str)

    for k in unified_manager.unknown_active_nodes.keys():
        node_spec_str = f"{k}@unknown"
        res.append(node_spec_str)

    for k in unified_manager.unknown_inactive_nodes.keys():
        node_spec_str = f"{k}@unknown"
        res.append(node_spec_str)

    return res


def for_each_nodes(nodes, act, allow_all=True, **kwargs):
    is_all = False
    if allow_all and 'all' in nodes:
        is_all = True
        nodes = get_all_installed_node_specs()
    else:
        nodes = [x for x in nodes if x.lower() not in ['comfy', 'comfyui', 'all']]

    total = len(nodes)
    failed = []
    for i, x in enumerate(nodes, 1):
        try:
            act(x, is_all=is_all, cnt_msg=f'{i}/{total}', **kwargs)
        except NodeInstallError:
            failed.append(git_utils.url_without_credentials(x))
        except Exception as e:
            print(f"ERROR: {e}")
            traceback.print_exc()
            failed.append(git_utils.url_without_credentials(x))

    if failed:
        print(f"\nFailed nodes ({len(failed)}/{total}): {', '.join(str(x) for x in failed)}", style="bold red")
        sys.exit(1)


app = typer.Typer()


@app.command(help="Display help for commands")
def help(ctx: typer.Context):
    print(ctx.find_root().get_help())
    ctx.exit(0)


@app.command(help="Install nodepacks")
def install(
        nodes: List[str] = typer.Argument(
            ..., help="List of nodepacks to install"
        ),
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the operation mode"
            ),
        ] = None,
        mode: str = typer.Option(
            None,
            help="remote|local|cache"
        ),
        no_deps: Annotated[
            Optional[bool],
            typer.Option(
                "--no-deps",
                show_default=False,
                help="Skip installing any Python dependencies",
            ),
        ] = False,
        uv_compile: Annotated[
            Optional[bool],
            typer.Option(
                "--uv-compile",
                show_default=False,
                help="After installing, batch-resolve all dependencies via uv pip compile",
            ),
        ] = False,
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
        exit_on_fail: bool = typer.Option(
            False,
            help="Exit on failure"
        )
):
    cmd_ctx.set_user_directory(user_directory)
    cmd_ctx.set_channel_mode(channel, mode)

    if uv_compile and no_deps:
        print("--uv-compile and --no-deps are mutually exclusive.", style="bold red")
        raise typer.Exit(1)

    if uv_compile:
        cmd_ctx.set_no_deps(True)
    else:
        cmd_ctx.set_no_deps(no_deps)

    pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, context.manager_files_path)
    for_each_nodes(nodes, act=install_node, raise_on_fail=exit_on_fail)

    _finalize_resolve(pip_fixer, uv_compile)


@app.command(help="Reinstall nodepacks")
def reinstall(
        nodes: List[str] = typer.Argument(
            ..., help="List of nodepacks to reinstall"
        ),
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the operation mode"
            ),
        ] = None,
        mode: str = typer.Option(
            None,
            help="remote|local|cache"
        ),
        no_deps: Annotated[
            Optional[bool],
            typer.Option(
                "--no-deps",
                show_default=False,
                help="Skip installing any Python dependencies",
            ),
        ] = False,
        uv_compile: Annotated[
            Optional[bool],
            typer.Option(
                "--uv-compile",
                show_default=False,
                help="After reinstalling, batch-resolve all dependencies via uv pip compile",
            ),
        ] = False,
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
):
    cmd_ctx.set_user_directory(user_directory)
    cmd_ctx.set_channel_mode(channel, mode)

    if uv_compile and no_deps:
        print("--uv-compile and --no-deps are mutually exclusive.", style="bold red")
        raise typer.Exit(1)

    if uv_compile:
        cmd_ctx.set_no_deps(True)
    else:
        cmd_ctx.set_no_deps(no_deps)

    pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, context.manager_files_path)
    for_each_nodes(nodes, act=reinstall_node)

    _finalize_resolve(pip_fixer, uv_compile)


@app.command(help="Uninstall nodepacks")
def uninstall(
        nodes: List[str] = typer.Argument(
            ..., help="List of nodepacks to uninstall"
        ),
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the operation mode"
            ),
        ] = None,
        mode: str = typer.Option(
            None,
            help="remote|local|cache"
        ),
):
    cmd_ctx.set_channel_mode(channel, mode)
    for_each_nodes(nodes, act=uninstall_node)


@app.command(help="Update nodepacks")
def update(
        nodes: List[str] = typer.Argument(
            ...,
            help="all|List of nodepacks to update"
        ),
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the operation mode"
            ),
        ] = None,
        mode: str = typer.Option(
            None,
            help="remote|local|cache"
        ),
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
        uv_compile: Annotated[
            Optional[bool],
            typer.Option(
                "--uv-compile",
                show_default=False,
                help="After updating, batch-resolve all dependencies via uv pip compile",
            ),
        ] = False,
):
    cmd_ctx.set_user_directory(user_directory)
    cmd_ctx.set_channel_mode(channel, mode)

    if uv_compile:
        cmd_ctx.set_no_deps(True)

    if 'all' in nodes:
        asyncio.run(auto_save_snapshot())

    pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, context.manager_files_path)

    for x in nodes:
        if x.lower() in ['comfyui', 'comfy', 'all']:
            update_comfyui()
            break

    update_parallel(nodes)

    _finalize_resolve(pip_fixer, uv_compile)


@app.command(help="Disable nodepacks")
def disable(
        nodes: List[str] = typer.Argument(
            ...,
            help="all|List of nodepacks to disable"
        ),
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the operation mode"
            ),
        ] = None,
        mode: str = typer.Option(
            None,
            help="remote|local|cache"
        ),
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
):
    cmd_ctx.set_user_directory(user_directory)
    cmd_ctx.set_channel_mode(channel, mode)

    if 'all' in nodes:
        asyncio.run(auto_save_snapshot())

    for_each_nodes(nodes, disable_node, allow_all=True)


@app.command(help="Enable nodepacks")
def enable(
        nodes: List[str] = typer.Argument(
            ...,
            help="all|List of nodepacks to enable"
        ),
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the operation mode"
            ),
        ] = None,
        mode: str = typer.Option(
            None,
            help="remote|local|cache"
        ),
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
):
    cmd_ctx.set_user_directory(user_directory)
    cmd_ctx.set_channel_mode(channel, mode)

    if 'all' in nodes:
        asyncio.run(auto_save_snapshot())

    for_each_nodes(nodes, enable_node, allow_all=True)


@app.command(help="Fix dependencies of nodepacks")
def fix(
        nodes: List[str] = typer.Argument(
            ...,
            help="all|List of nodepacks to fix"
        ),
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the operation mode"
            ),
        ] = None,
        mode: str = typer.Option(
            None,
            help="remote|local|cache"
        ),
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
        uv_compile: Annotated[
            Optional[bool],
            typer.Option(
                "--uv-compile",
                show_default=False,
                help="After fixing, batch-resolve all dependencies via uv pip compile",
            ),
        ] = False,
):
    cmd_ctx.set_user_directory(user_directory)
    cmd_ctx.set_channel_mode(channel, mode)

    if uv_compile:
        cmd_ctx.set_no_deps(True)

    if 'all' in nodes:
        asyncio.run(auto_save_snapshot())

    pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, context.manager_files_path)
    for_each_nodes(nodes, fix_node, allow_all=True, fixed=set())

    _finalize_resolve(pip_fixer, uv_compile)


@app.command("show-versions", help="Show all available versions of the node")
def show_versions(node_name: str):
    versions = cnr_utils.all_versions_of_node(node_name)
    if versions is None:
        print(f"Node not found in Comfy Registry: {node_name}")

    for x in versions:
        print(f"[{x['createdAt'][:10]}] {x['version']} -- {x['changelog']}")


@app.command("show", help="Show node list")
def show(
        arg: str = typer.Argument(
            help="installed|enabled|not-installed|disabled|all|cnr|snapshot|snapshot-list"
        ),
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the operation mode"
            ),
        ] = None,
        mode: str = typer.Option(
            None,
            help="remote|local|cache"
        ),
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
):
    valid_commands = [
        "installed",
        "enabled",
        "not-installed",
        "disabled",
        "all",
        "cnr",
        "snapshot",
        "snapshot-list",
    ]
    if arg not in valid_commands:
        typer.echo(f"Invalid command: `show {arg}`", err=True)
        exit(1)

    cmd_ctx.set_user_directory(user_directory)
    cmd_ctx.set_channel_mode(channel, mode)
    if arg == 'snapshot':
        show_snapshot()
    elif arg == 'snapshot-list':
        show_snapshot_list()
    else:
        show_list(arg)


@app.command("simple-show", help="Show node list (simple mode)")
def simple_show(
        arg: str = typer.Argument(
            help="installed|enabled|not-installed|disabled|all|snapshot|snapshot-list"
        ),
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the operation mode"
            ),
        ] = None,
        mode: str = typer.Option(
            None,
            help="remote|local|cache"
        ),
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
):
    valid_commands = [
        "installed",
        "enabled",
        "not-installed",
        "disabled",
        "all",
        "snapshot",
        "snapshot-list",
    ]
    if arg not in valid_commands:
        typer.echo(f"Invalid command: `show {arg}`", err=True)
        exit(1)

    cmd_ctx.set_user_directory(user_directory)
    cmd_ctx.set_channel_mode(channel, mode)

    if arg == 'snapshot':
        show_snapshot(True)
    elif arg == 'snapshot-list':
        show_snapshot_list(True)
    else:
        show_list(arg, True)



@app.command(
    "deps-in-workflow", help="Generate dependencies file from workflow (.json/.png)"
)
def deps_in_workflow(
        workflow: Annotated[
            str, typer.Option(show_default=False, help="Workflow file (.json/.png)")
        ],
        output: Annotated[
            str, typer.Option(show_default=False, help="Output file (.json)")
        ],
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the operation mode"
            ),
        ] = None,
        mode: str = typer.Option(
            None,
            help="remote|local|cache"
        ),
        user_directory: str = typer.Option(
            None,
            help="user directory"
        )
):
    cmd_ctx.set_user_directory(user_directory)
    cmd_ctx.set_channel_mode(channel, mode)

    input_path = workflow
    output_path = output

    if not os.path.exists(input_path):
        print(f"File not found: {input_path}", style="bold red")
        exit(1)

    used_exts, unknown_nodes = asyncio.run(core.extract_nodes_from_workflow(input_path, mode=cmd_ctx.mode, channel_url=cmd_ctx.channel))

    custom_nodes = {}
    for x in used_exts:
        custom_nodes[x] = {'state': core.simple_check_custom_node(x),
                           'hash': '-'
                           }

    res = {
        'custom_nodes': custom_nodes,
        'unknown_nodes': list(unknown_nodes)
    }

    with open(output_path, "w", encoding='utf-8') as output_file:
        json.dump(res, output_file, indent=4)

    print(f"Workflow dependencies are being saved into {output_path}.")


@app.command("save-snapshot", help="Save a snapshot of the current ComfyUI environment. If output path isn't provided. Save to ComfyUI-Manager/snapshots path.")
def save_snapshot(
        output: Annotated[
            str,
            typer.Option(
                show_default=False, help="Specify the output file path. (.json/.yaml)"
            ),
        ] = None,
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
        full_snapshot: Annotated[
            bool,
            typer.Option(
                show_default=False, help="If the snapshot should include nodepacks, ComfyUI version and pip versions (default), or only nodepack details"
            ),
        ] = True,
):
    cmd_ctx.set_user_directory(user_directory)

    if output is not None:
        if(not output.endswith('.json') and not output.endswith('.yaml')):
            print("ERROR: output path should be either '.json' or '.yaml' file.", style="bold red")
            raise typer.Exit(code=1)
    
        dir_path = os.path.dirname(output)
        
        if(dir_path != '' and not os.path.exists(dir_path)):
            print(f"ERROR: {output} path not exists.", style="bold red")
            raise typer.Exit(code=1)
        
    path = asyncio.run(core.save_snapshot_with_postfix('snapshot', output, not full_snapshot))
    print(f"Current snapshot is saved as `{path}`")


@app.command("restore-snapshot", help="Restore snapshot from snapshot file")
def restore_snapshot(
        snapshot_name: str,
        pip_non_url: Optional[bool] = typer.Option(
            default=None,
            show_default=False,
            is_flag=True,
            help="Restore for pip packages registered on PyPI.",
        ),
        pip_non_local_url: Optional[bool] = typer.Option(
            default=None,
            show_default=False,
            is_flag=True,
            help="Restore for pip packages registered at web URLs.",
        ),
        pip_local_url: Optional[bool] = typer.Option(
            default=None,
            show_default=False,
            is_flag=True,
            help="Restore for pip packages specified by local paths.",
        ),
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
        restore_to: Optional[str] = typer.Option(
            None,
            help="Manually specify the installation path for the nodepack. Ignore user directory."
        ),
        uv_compile: Annotated[
            Optional[bool],
            typer.Option(
                "--uv-compile",
                show_default=False,
                help="After restoring, batch-resolve all dependencies via uv pip compile",
            ),
        ] = False,
):
    cmd_ctx.set_user_directory(user_directory)

    if restore_to:
        cmd_ctx.update_custom_nodes_dir(restore_to)

    if uv_compile:
        cmd_ctx.set_no_deps(True)

    extras = []
    if pip_non_url:
        extras.append('--pip-non-url')

    if pip_non_local_url:
        extras.append('--pip-non-local-url')

    if pip_local_url:
        extras.append('--pip-local-url')

    print(f"PIPs restore mode: {extras}")

    if os.path.exists(snapshot_name):
        snapshot_path = os.path.abspath(snapshot_name)
    else:
        snapshot_path = os.path.join(cmd_ctx.get_snapshot_path(), snapshot_name)
        if not os.path.exists(snapshot_path):
            print(f"ERROR: `{snapshot_path}` is not exists.", style="bold red")
            exit(1)

    pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, context.manager_files_path)
    try:
        is_restored = asyncio.run(core.restore_snapshot(snapshot_path, extras))
    except Exception:
        print("ERROR: Failed to restore snapshot.", style="bold red")
        traceback.print_exc()
        if uv_compile:
            pip_fixer.fix_broken()
        raise typer.Exit(code=1)

    _finalize_resolve(pip_fixer, uv_compile)

    if not is_restored:
        raise typer.Exit(code=1)


APPLIED = {'install': 'INSTALLED', 'reinstall': 'REINSTALLED', 'uninstall': 'UNINSTALLED', 'update': 'UPDATED', 'fix': 'FIXED',
           'enable': 'ENABLED', 'disable': 'DISABLED', 'update-comfyui': 'UPDATED', 'switch-comfyui': 'SWITCHED'}


def apply_reserved_action(kind, params):
    if kind == 'update-comfyui':
        return core.update_comfyui(params['stable'])
    elif kind == 'switch-comfyui':
        return core.switch_comfyui(params['version'], params.get('from'))
    elif kind == 'install' and 'url' in params:
        return asyncio.run(glob_core.gitclone_install(params['url']))

    node_id = params['id']
    if kind == 'install':
        return asyncio.run(unified_manager.install_by_id(node_id, params['version'], params['channel'], params['mode'],
                                                         return_postinstall=params['skip_post_install'], repo_url=params['repo_url']))
    elif kind == 'reinstall':
        return asyncio.run(unified_manager.reinstall_by_id(node_id, params['version'], params['channel'], params['mode'], repo_url=params['repo_url']))
    elif kind == 'uninstall':
        return unified_manager.unified_uninstall(node_id, params['is_unknown'])
    elif kind == 'update':
        return unified_manager.unified_update(node_id, params['version'])
    elif kind == 'fix':
        return unified_manager.unified_fix(node_id, params['version'])
    elif kind == 'enable':
        return unified_manager.unified_enable(node_id, params['version'])
    elif kind == 'disable':
        return unified_manager.unified_disable(node_id, params['is_unknown'])

    return core.ManagedResult(kind).fail(f"Unexpected kind: {kind}")


def install_script_lines():
    try:
        with open(os.path.join(context.manager_startup_script_path, 'install-scripts.txt'), 'rb') as file:
            return file.readlines()
    except FileNotFoundError:
        return []


def name_the_scripts_left_to_the_start(key, before):
    """Add `key` to the install scripts and the deletions that its action left to the start, so that the start reports them as the action's."""
    lines = install_script_lines()
    named = []
    for line in lines:
        script = None if line in before else manager_util.parse_install_script_line(line)
        named.append(f"{script + [key]}\n".encode('utf-8') if script and script[1] in ('#LAZY-INSTALL-SCRIPT', '#LAZY-DELETE-NODEPACK') else line)
    if named == lines:
        return
    fd, temp_path = tempfile.mkstemp(dir=context.manager_startup_script_path, prefix='install-scripts.txt.')
    try:
        with os.fdopen(fd, 'wb') as file:
            file.writelines(named)
        os.replace(temp_path, os.path.join(context.manager_startup_script_path, 'install-scripts.txt'))
    except OSError:
        os.remove(temp_path)
        raise


@app.command("apply-reserved", help="Carry out the actions reserved for the start (used by the start of ComfyUI)")
def apply_reserved(
        reserved_path: str,
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
        custom_nodes_path: Optional[List[str]] = typer.Option(
            None,
            help="A custom nodes folder of the ComfyUI that reserved the actions, in its order. The first is where an install goes."
        ),
        resolver_runs_next: Annotated[
            Optional[bool],
            typer.Option(
                "--resolver-runs-next",
                show_default=False,
                help="The start runs the unified dependency resolver next: leave the requirements and the install scripts to it",
            ),
        ] = False,
):
    cmd_ctx.set_user_directory(user_directory)

    if resolver_runs_next:
        manager_util.use_unified_resolver = True

    try:
        actions = sorted(reserved_actions.read(reserved_path).items(), key=lambda item: item[0] == reserved_actions.COMFYUI_KEY)
    except (ValueError, KeyError, TypeError, OSError) as e:
        # set aside once, so that no later start reads it again; when it cannot be moved either, it stays for the next start
        unreadable = {'file': reserved_actions.set_aside(reserved_path), 'reason': str(e)}
        reserved_actions.write_results({}, unreadable)
        print(f"The scheduled actions could not be read, so they were not carried out and are set aside as '{unreadable['file']}': {e}", style="bold red")
        raise typer.Exit(code=1)

    def result(action, status, msg):
        return {'kind': action['kind'], 'status': status, 'msg': msg, **({'git_url': True} if 'url' in action['params'] else {})}

    results = {}
    try:
        if custom_nodes_path:
            cmd_ctx.update_custom_nodes_dir(*custom_nodes_path)
        cmd_ctx.set_channel_mode(None, None)
        pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, context.manager_files_path)
        for i, (key, action) in enumerate(actions, 1):
            kind = action['kind']
            before = set(install_script_lines())
            try:
                res = apply_reserved_action(kind, action['params'])
                status = 'error' if not res.result else 'skip' if res.action == 'skip' else 'success'
                msg = (res.msg if res.result else res.reason) or ''
                name_the_scripts_left_to_the_start(key, before)
            except Exception as e:
                traceback.print_exc()
                status, msg = 'error', core.failure_reason(e)

            results[key] = result(action, status, msg)
            if status == 'success':
                print(f"{i}/{len(actions)} [{APPLIED[kind]:^11}] {key:50}")
            elif status == 'skip':
                print(f"{i}/{len(actions)} [  SKIPPED  ] {key:50} => {msg}")
            else:
                print(f"{i}/{len(actions)} [  FAILED   ] {key:50} => {kind}: {msg}", style="bold red")
    except BaseException as e:
        for key, action in actions:
            if key not in results:
                results[key] = result(action, 'error', core.failure_reason(e))
        raise
    finally:
        reserved_actions.write_results(results)
    pip_fixer.fix_broken()

    if any(x['status'] == 'error' for x in results.values()):
        raise typer.Exit(code=1)


@app.command(
    "restore-dependencies", help="Restore dependencies from whole installed nodepacks."
)
def restore_dependencies(
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
        uv_compile: Annotated[
            Optional[bool],
            typer.Option(
                "--uv-compile",
                show_default=False,
                help="After restoring, batch-resolve all dependencies via uv pip compile",
            ),
        ] = False,
):
    cmd_ctx.set_user_directory(user_directory)

    if uv_compile:
        cmd_ctx.set_no_deps(True)

    node_paths = []

    for base_path in cmd_ctx.get_custom_nodes_paths():
        for name in os.listdir(base_path):
            target = os.path.join(base_path, name)
            if os.path.isdir(target) and not name.endswith('.disabled') and name != '__pycache__':
                node_paths.append(target)

    total = len(node_paths)
    i = 1

    pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, context.manager_files_path)
    for x in node_paths:
        print("----------------------------------------------------------------------------------------------------")
        print(f"Restoring [{i}/{total}]: {x}")
        unified_manager.execute_install_script('', x, no_deps=bool(uv_compile))
        i += 1

    _finalize_resolve(pip_fixer, uv_compile)


@app.command(
    "post-install", help="Install dependencies and execute installation script"
)
def post_install(
        path: str = typer.Argument(
            help="path to nodepack",
        )
):
    path = os.path.expanduser(path)

    pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, context.manager_files_path)
    unified_manager.execute_install_script('', path)
    pip_fixer.fix_broken()


@app.command(
    "install-deps",
    help="Install dependencies from dependencies file(.json) or workflow(.png/.json)",
)
def install_deps(
        deps: str = typer.Argument(
            help="Dependency spec file (.json)",
        ),
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the operation mode"
            ),
        ] = None,
        mode: str = typer.Option(
            None,
            help="remote|local|cache"
        ),
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
        uv_compile: Annotated[
            Optional[bool],
            typer.Option(
                "--uv-compile",
                show_default=False,
                help="After installing, batch-resolve all dependencies via uv pip compile",
            ),
        ] = False,
):
    cmd_ctx.set_user_directory(user_directory)
    cmd_ctx.set_channel_mode(channel, mode)

    if uv_compile:
        cmd_ctx.set_no_deps(True)

    asyncio.run(auto_save_snapshot())

    if not os.path.exists(deps):
        print(f"File not found: {deps}", style="bold red")
        exit(1)
    else:
        with open(deps, 'r', encoding="UTF-8", errors="ignore") as json_file:
            try:
                json_obj = json.load(json_file)
            except Exception:
                print(f"Invalid json file: {deps}", style="bold red")
                exit(1)

            pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, context.manager_files_path)
            for k in json_obj['custom_nodes'].keys():
                state = core.simple_check_custom_node(k)
                if state == 'installed':
                    continue
                elif state == 'not-installed':
                    asyncio.run(glob_core.gitclone_install(k, no_deps=bool(uv_compile)))
                else:  # disabled
                    cnr = unified_manager.get_cnr_by_repo(k)
                    enable_node(cnr['id'] if cnr else core.unknown_node_id(k))

            _finalize_resolve(pip_fixer, uv_compile)

        print("Dependency installation and activation complete.")


def _finalize_resolve(pip_fixer, uv_compile) -> None:
    """Run batch resolution if --uv-compile is set, then fix broken packages."""
    if uv_compile:
        try:
            _run_unified_resolve()
        except ImportError as e:
            print(f"Failed to import unified_dep_resolver: {e}", style="bold red")
            raise typer.Exit(1)
        except typer.Exit:
            raise
        except Exception as e:
            print(f"Batch resolution failed: {e}", style="bold red")
            raise typer.Exit(1)
        finally:
            pip_fixer.fix_broken()
    else:
        pip_fixer.fix_broken()


def _run_unified_resolve():
    """Shared logic for unified batch dependency resolution."""
    from comfyui_manager.common.unified_dep_resolver import (
        UnifiedDepResolver,
        UvNotAvailableError,
        attribute_conflicts,
        collect_base_requirements,
        collect_node_pack_paths,
    )

    node_pack_paths = collect_node_pack_paths(cmd_ctx.get_custom_nodes_paths())
    if not node_pack_paths:
        print("No nodepacks found.", style="bold yellow")
        return

    print(f"Resolving dependencies for {len(node_pack_paths)} nodepack(s)...")

    resolver = UnifiedDepResolver(
        node_pack_paths=node_pack_paths,
        base_requirements=collect_base_requirements(comfy_path),
        blacklist=cm_global.pip_blacklist,
        overrides=cm_global.pip_overrides,
        downgrade_blacklist=cm_global.pip_downgrade_blacklist,
    )
    try:
        result = resolver.resolve_and_install()
    except UvNotAvailableError:
        print("uv is not available. Install uv to use this feature.", style="bold red")
        raise typer.Exit(1)

    if result.success:
        collected = result.collected
        if collected:
            print(
                f"Resolved {len(collected.requirements)} deps "
                f"from {len(collected.sources)} source(s) "
                f"(skipped {len(collected.skipped)}).",
                style="bold green",
            )
        else:
            print("Resolution complete (no deps needed).", style="bold green")
    else:
        print(f"Resolution failed: {result.error}", style="bold red")
        if result.lockfile and result.lockfile.conflicts and result.collected:
            attributed = attribute_conflicts(result.collected.sources, result.lockfile.conflicts)
            if attributed:
                print("Conflicting packages (by nodepack):", style="bold yellow")
                for pkg_name, requesters in sorted(attributed.items()):
                    print(f"  {pkg_name}:", style="yellow")
                    for pack_path, pkg_spec in requesters:
                        print(f"    {os.path.basename(pack_path)}  →  {pkg_spec}")
        raise typer.Exit(1)


@app.command(
    "uv-sync",
    help="Batch-resolve and install all nodepack dependencies via uv pip compile.",
)
def unified_uv_compile(
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
):
    cmd_ctx.set_user_directory(user_directory)

    pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, context.manager_files_path)
    try:
        _run_unified_resolve()
    except ImportError as e:
        print(f"Failed to import unified_dep_resolver: {e}", style="bold red")
        raise typer.Exit(1)
    except typer.Exit:
        raise
    except Exception as e:
        print(f"Unexpected error: {e}", style="bold red")
        raise typer.Exit(1)
    finally:
        pip_fixer.fix_broken()


@app.command(help="Clear reserved startup action in ComfyUI-Manager")
def clear():
    cancel()


@app.command("export-custom-node-ids", help="Export nodepack ids")
def export_custom_node_ids(
        path: str,
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the operation mode"
            ),
        ] = None,
        mode: str = typer.Option(
            None,
            help="remote|local|cache"
        ),
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
):
    cmd_ctx.set_user_directory(user_directory)
    cmd_ctx.set_channel_mode(channel, mode)

    with open(path, "w", encoding='utf-8') as output_file:
        for x in unified_manager.cnr_map.keys():
            print(x, file=output_file)

        try:
            custom_nodes = asyncio.run(unified_manager.get_custom_nodes(channel=cmd_ctx.channel, mode=cmd_ctx.mode))
        except core.InvalidChannel as e:
            print(f"ERROR: {e.reason}", style="bold red")
            raise typer.Exit(code=1)
        for x in custom_nodes.values():
            if 'cnr_latest' not in x:
                if len(x['files']) == 1:
                    repo_url = x['files'][0]
                    node_id = repo_url.split('/')[-1]
                    print(f"{node_id}@unknown", file=output_file)

                if 'id' in x:
                    print(f"{x['id']}@unknown", file=output_file)


@app.command("update-cache", help="Force-fetch all remote data and populate local cache (blocking)")
def update_cache(
        channel: Annotated[
            str,
            typer.Option(
                show_default=False,
                help="Specify the channel"
            ),
        ] = None,
        user_directory: str = typer.Option(
            None,
            help="user directory"
        ),
):
    cmd_ctx.set_user_directory(user_directory)
    if channel is not None:
        cmd_ctx.channel = channel

    asyncio.run(_force_update_cache(cmd_ctx.channel))


async def _force_update_cache(channel):
    """Fetch all remote data and save to cache, bypassing pip/offline guards."""
    core.refresh_channel_dict()
    config = core.get_config()
    channel_url = config['channel_url']

    os.makedirs(manager_util.cache_dir, exist_ok=True)

    failed = []

    # Step 1: Fetch channel JSON files directly (bypasses get_data_by_mode pip guard)
    filenames = [
        "custom-node-list.json",
        "extension-node-map.json",
        "model-list.json",
        "github-stats.json",
    ]

    async def fetch_and_cache(filename):
        try:
            if config.get('default_cache_as_channel_url'):
                uri = f"{channel_url}/{filename}"
            else:
                uri = f"{core.DEFAULT_CHANNEL}/{filename}"

            cache_uri = str(manager_util.simple_hash(uri)) + '_' + filename
            cache_uri = os.path.join(manager_util.cache_dir, cache_uri)

            json_obj = await manager_util.get_data(uri, silent=True)

            if not manager_util.write_cache_file(cache_uri, json_obj):
                raise OSError("the cache file is in use")

            print(f"  [CACHED] {filename}")
        except Exception as e:
            print(f"  [FAILED] {filename}: {e}", style="bold red")
            failed.append(filename)

    print("Fetching channel data...")
    await asyncio.gather(*[fetch_and_cache(f) for f in filenames])

    # Step 2: Reload unified_manager with remote mode
    # cache_mode='remote' makes cache_mode==False in get_cnr_data,
    # which bypasses the dont_wait block and triggers blocking fetch_all()
    print("Fetching CNR registry data...")
    try:
        await unified_manager.reload('remote', dont_wait=False)
    except Exception as e:
        print(f"  [FAILED] CNR registry: {e}", style="bold red")
        failed.append("CNR registry")

    # Step 3: Load nightly data (cache files now exist from Step 1)
    print("Loading nightly data...")
    await unified_manager.load_nightly(channel or 'default', 'cache')

    if failed:
        print(f"\nCache update incomplete. Failed: {', '.join(failed)}", style="bold red")
        sys.exit(1)
    else:
        print("Cache update complete.", style="bold green")


def main():
    app()


if __name__ == '__main__':
    sys.argv[0] = re.sub(r'(-script\.pyw|\.exe)?$', '', sys.argv[0])
    sys.exit(app())
