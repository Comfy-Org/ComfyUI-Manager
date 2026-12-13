import os
import subprocess
import sys
import atexit
import threading
import re
import locale
import platform
import json
import logging
import traceback

from .common import security_check
from .common import manager_util
from .common import cm_global
from .common import manager_downloader
from .common import manager_security
from .common.timestamp_utils import current_timestamp
import folder_paths

manager_util.add_python_path_to_env()


cm_global.pip_blacklist = {'torch', 'torchaudio', 'torchsde', 'torchvision'}
cm_global.pip_downgrade_blacklist = ['torch', 'torchaudio', 'torchsde', 'torchvision', 'transformers', 'safetensors', 'kornia']


def skip_pip_spam(x):
    return ('Requirement already satisfied:' in x) or ("DEPRECATION: Loading egg at" in x)


message_collapses = [skip_pip_spam]
import_failed_extensions = set()
cm_global.variables['cm.on_revision_detected_handler'] = []
enable_file_logging = True
# When file logging is on, strip ANSI color/escape codes from the bytes written to
# the disk log so the file stays plain and readable. The console ALWAYS keeps its
# original (colored) output -- this only ever touches the file branch of sync_write.
# Default on; set `strip_ansi_file_logging = False` in config.ini to keep ANSI in the file.
strip_ansi_file_logging = True


def register_message_collapse(f):
    global message_collapses
    message_collapses.append(f)


def is_import_failed_extension(name):
    global import_failed_extensions
    return name in import_failed_extensions


comfy_path = os.environ.get('COMFYUI_PATH')
comfy_base_path = os.environ.get('COMFYUI_FOLDERS_BASE_PATH')

if comfy_path is None:
    comfy_path = os.path.abspath(os.path.dirname(sys.modules['__main__'].__file__))
    os.environ['COMFYUI_PATH'] = comfy_path

if comfy_base_path is None:
    comfy_base_path = comfy_path


sys.__comfyui_manager_register_message_collapse = register_message_collapse
sys.__comfyui_manager_is_import_failed_extension = is_import_failed_extension
cm_global.register_api('cm.register_message_collapse', register_message_collapse)
cm_global.register_api('cm.is_import_failed_extension', is_import_failed_extension)


comfyui_manager_path = os.path.abspath(os.path.dirname(__file__))

custom_nodes_base_path = folder_paths.get_folder_paths('custom_nodes')[0]
manager_files_path = folder_paths.get_system_user_directory("manager")
manager_security.ensure_nodepack_whitelist(manager_files_path)
manager_pip_overrides_path = os.path.join(manager_files_path, "pip_overrides.json")
manager_pip_blacklist_path = os.path.join(manager_files_path, "pip_blacklist.list")
restore_snapshot_path = os.path.join(manager_files_path, "startup-scripts", "restore-snapshot.json")
reserved_actions_path = os.path.join(manager_files_path, "startup-scripts", "reserved-actions.json")
reserved_actions_result_path = os.path.join(manager_files_path, "reserved-actions-result.json")
manager_config_path = os.path.join(manager_files_path, 'config.ini')

default_conf = {}

def read_config():
    global default_conf
    try:
        import configparser
        config = configparser.ConfigParser(strict=False, interpolation=None)
        config.read(manager_config_path)
        default_conf = config['default']
    except Exception:
        pass

def read_uv_mode():
    if 'use_uv' in default_conf:
        manager_util.use_uv = default_conf['use_uv'].lower() == 'true'


def read_unified_resolver_mode():
    if 'use_unified_resolver' in default_conf:
        manager_util.use_unified_resolver = default_conf['use_unified_resolver'].lower() == 'true'


def read_dependency_management_mode():
    # Config: [default] dependency_management = on|off (default on).
    # Env override: COMFYUI_MANAGER_DEPENDENCY_MANAGEMENT=on|off wins over config.
    # `off` opts out of automatic Python-package mutation Manager performs at
    # startup (PIPFixer auto-heal, unified resolver batch).
    # Intended for distro-packaged / externally-managed Python environments
    # where the interpreter is read-only (Nix, Guix, system packages, etc.).
    manager_util.apply_dependency_management_setting(default_conf.get('dependency_management'))

    if not manager_util.dependency_management_enabled:
        logging.info("[ComfyUI-Manager] dependency management disabled; auto-install/upgrade/uninstall paths will be skipped.")


def check_file_logging():
    global enable_file_logging
    if 'file_logging' in default_conf and default_conf['file_logging'].lower() == 'false':
        enable_file_logging = False

def check_strip_ansi_file_logging():
    global strip_ansi_file_logging
    if 'strip_ansi_file_logging' in default_conf and default_conf['strip_ansi_file_logging'].lower() == 'false':
        strip_ansi_file_logging = False


def set_git_executable():
    # read as written: a path of Windows may hold a `%`, which the parser takes as the start of a reference
    git_exe = default_conf.get('git_exe', '', raw=True) if 'git_exe' in default_conf else ''
    if git_exe != '':
        os.environ['GIT_EXE_PATH'] = git_exe


read_config()
set_git_executable()
from .common import git_compat  # noqa: E402
print(git_compat.BACKEND_LINE, file=sys.stderr)
read_uv_mode()
read_unified_resolver_mode()
read_dependency_management_mode()
security_check.security_check()
check_file_logging()
check_strip_ansi_file_logging()

# Module-level flag set by startup batch resolver when it succeeds.
# Used by execute_lazy_install_script() to skip per-node pip installs.
_unified_resolver_succeeded = False

cm_global.pip_overrides = {}

if os.path.exists(manager_pip_overrides_path):
    with open(manager_pip_overrides_path, 'r', encoding="UTF-8", errors="ignore") as json_file:
        cm_global.pip_overrides = json.load(json_file)


if os.path.exists(manager_pip_blacklist_path):
    with open(manager_pip_blacklist_path, 'r', encoding="UTF-8", errors="ignore") as f:
        for x in f.readlines():
            y = x.strip()
            if y != '':
                cm_global.pip_blacklist.add(y)


std_log_lock = threading.Lock()


def handle_stream(stream, prefix):
    stream.reconfigure(encoding=locale.getpreferredencoding(), errors='backslashreplace')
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


def process_wrap(cmd_str, cwd_path, handler=None, env=None):
    process = subprocess.Popen(cmd_str, cwd=cwd_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)

    if handler is None:
        handler = handle_stream

    stdout_thread = threading.Thread(target=handler, args=(process.stdout, ""))
    stderr_thread = threading.Thread(target=handler, args=(process.stderr, "[!]"))

    stdout_thread.start()
    stderr_thread.start()

    stdout_thread.join()
    stderr_thread.join()

    return process.wait()


original_stdout = sys.stdout


def try_get_custom_nodes(x):
    for custom_nodes_dir in folder_paths.get_folder_paths('custom_nodes'):
        if x.startswith(custom_nodes_dir):
            relative_path = os.path.relpath(x, custom_nodes_dir)
            next_segment = relative_path.split(os.sep)[0]
            if next_segment.lower() != 'comfyui-manager':
                return next_segment, os.path.join(custom_nodes_dir, next_segment)
    return None


def extract_origin_module():
    stack = traceback.extract_stack()[:-2]
    for frame in reversed(stack):
        info = try_get_custom_nodes(frame.filename)
        if info is None:
            continue
        else:
            return info
    return None

def extract_origin_module_from_strings(file_paths):
    for filepath in file_paths:
        info = try_get_custom_nodes(filepath)
        if info is None:
            continue
        else:
            return info
    return None


def finalize_startup():
    res = {}
    for k, v in cm_global.error_dict.items():
        if v['path'] in import_failed_extensions:
            res[k] = v

    cm_global.error_dict = res


try:
    if '--port' in sys.argv:
        port_index = sys.argv.index('--port')
        if port_index + 1 < len(sys.argv):
            port = int(sys.argv[port_index + 1])
            postfix = f"_{port}"
        else:
            postfix = ""
    else:
        postfix = ""

    # Logger setup
    log_path_base = None
    if enable_file_logging:
        log_path_base = os.path.join(folder_paths.user_directory, 'comfyui')

        if not os.path.exists(folder_paths.user_directory):
            os.makedirs(folder_paths.user_directory)

        if os.path.exists(f"{log_path_base}{postfix}.log"):
            if os.path.exists(f"{log_path_base}{postfix}.prev.log"):
                if os.path.exists(f"{log_path_base}{postfix}.prev2.log"):
                    os.remove(f"{log_path_base}{postfix}.prev2.log")
                os.rename(f"{log_path_base}{postfix}.prev.log", f"{log_path_base}{postfix}.prev2.log")
            os.rename(f"{log_path_base}{postfix}.log", f"{log_path_base}{postfix}.prev.log")

        log_file = open(f"{log_path_base}{postfix}.log", "w", encoding="utf-8", errors="ignore")

    log_lock = threading.Lock()

    original_stdout = sys.stdout
    original_stderr = sys.stderr

    if original_stdout.encoding.lower() == 'utf-8':
        write_stdout = original_stdout.write
        write_stderr = original_stderr.write
    else:
        def wrapper_stdout(msg):
            original_stdout.write(msg.encode('utf-8').decode(original_stdout.encoding, errors="ignore"))
            
        def wrapper_stderr(msg):
            original_stderr.write(msg.encode('utf-8').decode(original_stderr.encoding, errors="ignore"))

        write_stdout = wrapper_stdout
        write_stderr = wrapper_stderr

    pat_tqdm = r'\d+%.*\[(.*?)\]'
    pat_import_fail = r'seconds \(IMPORT FAILED\):(.*)$'
    # CSI (ECMA-48) escape sequences: ESC [ <params: digits/;/> <?> <final letter>.
    # Covers SGR color codes (m), cursor moves, clears, and the tqdm/progress-bar
    # control codes that also land in the startup log.
    pat_ansi = r'\x1b\[[0-9;?]*[a-zA-Z]'

    is_start_mode = True


    class ComfyUIManagerLogger:
        def __init__(self, is_stdout):
            self.is_stdout = is_stdout
            self.encoding = "utf-8"
            self.last_char = ''
            self.console_is_gone = False

        def fileno(self):
            try:
                if self.is_stdout:
                    return original_stdout.fileno()
                else:
                    return original_stderr.fileno()
            except AttributeError:
                # Handle error
                raise ValueError("The object does not have a fileno method")

        def isatty(self):
            # Delegate to the real console we wrap, not a hardcoded False.
            # Returning False here made colorama (and any ANSI-aware lib) believe
            # the stream is a pipe and strip every ANSI code from the print() path
            # in both the console and the file log. The console still receives the
            # text unchanged -- this only tells colorama the truth about the target.
            stream = original_stdout if self.is_stdout else original_stderr
            try:
                return stream.isatty()
            except (AttributeError, ValueError, OSError):
                return False

        @property
        def closed(self):
            # Same reasoning as isatty(): without this attribute, colorama's
            # StreamWrapper.closed falls back to True (AttributeError -> closed),
            # which again forces strip=True. Report the real underlying state.
            if log_file.closed:
                # after close_log() nothing can be written through this logger;
                # colorama, which keeps it, would write its reset at exit
                return True

            stream = original_stdout if self.is_stdout else original_stderr
            try:
                return stream.closed
            except AttributeError:
                # the output still goes to a stream that cannot say whether it is closed
                return False
            except ValueError:
                # a detached stream
                return True

        def write(self, message):
            global is_start_mode

            if any(f(message) for f in message_collapses):
                return

            if is_start_mode:
                match = re.search(pat_import_fail, message)
                if match:
                    import_failed_extensions.add(match.group(1).strip())

                if not self.is_stdout:
                    origin_info = extract_origin_module()
                    if origin_info is not None:
                        name, origin_path = origin_info
                        
                        if name != 'comfyui-manager':
                            if name not in cm_global.error_dict:
                                cm_global.error_dict[name] = {'name': name, 'path': origin_path, 'msg': ''}

                            cm_global.error_dict[name]['msg'] += message

            if not self.is_stdout:
                match = re.search(pat_tqdm, message)
                if match:
                    message = re.sub(r'([#|])\d', r'\1▌', message)
                    message = re.sub('#', '█', message)
                    if '100%' in message:
                        self.sync_write(message)
                    else:
                        self.write_console(message)
                else:
                    self.sync_write(message)
            else:
                self.sync_write(message)

        def write_console(self, message):
            # A console that is gone does not come back, and ComfyUI's stream keeps every write
            # it could not flush, so it is not written to again.
            if self.console_is_gone:
                return

            try:
                if self.is_stdout:
                    write_stdout(message)
                    original_stdout.flush()
                else:
                    write_stderr(message)
                    original_stderr.flush()
            except BlockingIOError:
                pass
            except OSError:
                self.console_is_gone = True

        def _file_message(self, message):
            # The disk log is the ONLY place file content and console content are
            # allowed to diverge: here we drop ANSI so the file stays plain text.
            # The console path below always uses the
            # original, unmodified message, so its coloring is never affected.
            if strip_ansi_file_logging:
                return re.sub(pat_ansi, '', message)
            return message

        def sync_write(self, message, file_only=False):
            with log_lock:
                # after close_log() the output goes to the console only
                if not log_file.closed:
                    file_message = self._file_message(message)
                    timestamp = current_timestamp()
                    if self.last_char != '\n':
                        log_file.write(file_message)
                    else:
                        log_file.write(f"[{timestamp}] {file_message}")

                    try:
                        log_file.flush()
                    except Exception:
                        pass

                self.last_char = message if message == '' else message[-1]

            if not file_only:
                with std_log_lock:
                    self.write_console(message)

        def flush(self):
            try:
                log_file.flush()
            except Exception:
                pass

            with std_log_lock:
                try:
                    if self.is_stdout:
                        original_stdout.flush()
                    else:
                        original_stderr.flush()
                except (OSError, ValueError):
                    pass

        def close(self):
            self.flush()

        def reconfigure(self, *args, **kwargs):
            pass

        # You can close through sys.stderr.close_log()
        def close_log(self):
            sys.stderr = original_stderr
            sys.stdout = original_stdout
            with log_lock:
                log_file.close()
            
    def close_log():
        sys.stderr = original_stderr
        sys.stdout = original_stdout
        # a write that has found the file open finishes first
        with log_lock:
            log_file.close()


    if enable_file_logging:
        sys.stdout = ComfyUIManagerLogger(True)
        stderr_wrapper = ComfyUIManagerLogger(False)
        sys.stderr = stderr_wrapper

        atexit.register(close_log)
    else:
        sys.stdout.close_log = lambda: None
        stderr_wrapper = None


    class LoggingHandler(logging.Handler):
        def emit(self, record):
            global is_start_mode

            try:
                message = record.getMessage()
            except Exception as e:
                try:
                    error = f"{type(e).__name__}: {e}"
                except Exception:
                    # an error can carry the message that cannot be turned into text
                    error = type(e).__name__
                message = f"<<logging error>>: {record.pathname}:{record.lineno} - {error}"

            if is_start_mode:
                match = re.search(pat_import_fail, message)
                if match:
                    import_failed_extensions.add(match.group(1).strip())

                if 'Traceback' in message:
                    file_lists = self._extract_file_paths(message)
                    origin_info = extract_origin_module_from_strings(file_lists)
                    if origin_info is not None:
                        name, origin_path = origin_info
                        
                        if name != 'comfyui-manager':
                            if name not in cm_global.error_dict:
                                cm_global.error_dict[name] = {'name': name, 'path': origin_path, 'msg': ''}

                            cm_global.error_dict[name]['msg'] += message

                if 'Starting server' in message:
                    is_start_mode = False
                    finalize_startup()

            try:
                if record.exc_info and not record.exc_text:
                    record.exc_text = logging.Formatter().formatException(record.exc_info)
                if record.exc_text:
                    message += '\n' + record.exc_text
                if record.stack_info:
                    message += '\n' + record.stack_info
            except Exception as e:
                message += f"\n<<logging error>>: the traceback of {record.pathname}:{record.lineno} - {type(e).__name__}"

            if stderr_wrapper:
                stderr_wrapper.sync_write(message+'\n', file_only=True)

        def _extract_file_paths(self, msg):
            file_paths = []
            for line in msg.split('\n'):
                match = re.findall(r'File \"(.*?)\", line \d+', line)
                for x in match:
                    if not x.startswith('<'):
                        file_paths.extend(match)
            return file_paths


    logging.getLogger().addHandler(LoggingHandler())


except Exception as e:
    print(f"[ComfyUI-Manager] Logging failed: {e}")


print("** ComfyUI startup time:", current_timestamp())
print("** Platform:", platform.system())
print("** Python version:", sys.version)
print("** Python executable:", sys.executable)
print("** ComfyUI Path:", comfy_path)
print("** ComfyUI Base Folder Path:", comfy_base_path)
print("** User directory:", folder_paths.user_directory)
print("** ComfyUI-Manager config path:", manager_config_path)


if log_path_base is not None:
    print("** Log path:", os.path.abspath(f'{log_path_base}.log'))
else:
    print("** Log path: file logging is disabled")


def read_downgrade_blacklist():
    try:
        if 'downgrade_blacklist' in default_conf:
            items = default_conf['downgrade_blacklist'].split(',')
            items = [x.strip() for x in items if x != '']
            cm_global.pip_downgrade_blacklist += items
            cm_global.pip_downgrade_blacklist = list(set(cm_global.pip_downgrade_blacklist))
    except Exception:
        pass


read_downgrade_blacklist()


def check_bypass_ssl():
    try:
        import ssl
        if 'bypass_ssl' in default_conf and default_conf['bypass_ssl'].lower() == 'true':
            print(f"[ComfyUI-Manager] WARN: Unsafe - SSL verification bypass option is Enabled. (see {manager_config_path})")
            ssl._create_default_https_context = ssl._create_unverified_context  # SSL certificate error fix.
    except Exception:
        pass

check_bypass_ssl()


# Perform install
processed_install = set()
script_list_path = os.path.join(manager_files_path, "startup-scripts", "install-scripts.txt")
pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, manager_files_path)


def is_installed(name, reinstall=False):
    name = name.strip()

    if name.startswith('#'):
        return True

    reason = manager_util.pip_block_reason(name, cm_global.pip_blacklist, cm_global.pip_downgrade_blacklist)
    if reason is not None:
        if reason == 'downgrade blacklisted':
            print(f"[ComfyUI-Manager] skip black listed pip installation: '{name}'")
        return True

    pkg_name, extras, clauses = manager_util.parse_pip_spec(name)
    if extras:
        return False  # extras to add: let pip decide

    if clauses and clauses[0][0] == '@':
        return not reinstall and manager_util.installed_from(clauses[0][1], pkg_name) is not None

    if pkg_name is None:
        return False  # a path or an option: let pip decide

    pkg = manager_util.get_installed_packages().get(pkg_name)
    if pkg is None:
        return False  # update if not installed

    if manager_util.requires_newer_version(clauses, pkg):
        return False

    return True       # prevent downgrade


def run_scheduled_cm_cli(command, path, *options):
    def msg_capture(stream, prefix):
        stream.reconfigure(encoding=locale.getpreferredencoding(), errors='backslashreplace')
        for msg in stream:
            if prefix == '[!]' and ('it/s]' in msg or 's/it]' in msg) and ('%|' in msg or 'it [' in msg):
                if msg.startswith('100%'):
                    print('\r' + msg, end="", file=sys.stderr),
                else:
                    print('\r'+msg[:-1], end="", file=sys.stderr),
            else:
                if prefix == '[!]':
                    print(prefix, msg, end="", file=sys.stderr)
                else:
                    print(prefix, msg, end="")

    new_env = os.environ.copy()
    if 'COMFYUI_FOLDERS_BASE_PATH' not in new_env:
        new_env["COMFYUI_FOLDERS_BASE_PATH"] = comfy_path

    if 'COMFYUI_PATH' not in new_env:
        new_env['COMFYUI_PATH'] = os.path.dirname(folder_paths.__file__)

    from comfy.cli_args import args

    allow_flagged = default_conf.get('allow_flagged_nodepack_install', '').lower() == 'true'
    new_env['_COMFYUI_MANAGER_CNR_ALLOW_FLAGGED'] = str(
        allow_flagged or manager_security.is_loopback_listener(args.listen)
    ).lower()
    new_env['_COMFYUI_MANAGER_CNR_WHITELIST_DIR'] = manager_files_path
    cmd_str = [sys.executable, '-m', 'cm_cli', command, path, '--user-directory', manager_files_path, *options]
    return process_wrap(cmd_str, custom_nodes_base_path, handler=msg_capture, env=new_env)


if os.path.exists(restore_snapshot_path):
    try:
        print("[ComfyUI-Manager] Restore snapshot.")
        exit_code = run_scheduled_cm_cli('restore-snapshot', restore_snapshot_path, '--restore-to', custom_nodes_base_path)

        if exit_code != 0:
            print("[ComfyUI-Manager] Restore snapshot failed.")
        else:
            print("[ComfyUI-Manager] Restore snapshot done.")

    except Exception as e:
        print(e)
        print("[ComfyUI-Manager] Restore snapshot failed.")

    os.remove(restore_snapshot_path)


script_executed = False

if os.path.exists(reserved_actions_path):
    try:
        if os.path.exists(reserved_actions_result_path):
            os.remove(reserved_actions_result_path)
    except OSError as e:
        # a report left in place would be read as the report of this start
        print(f"[ComfyUI-Manager] The report of an earlier start cannot be removed, so the reserved actions are not carried out and stay reserved: {e}")
    else:
        exit_code = None
        try:
            print("[ComfyUI-Manager] Carry out the reserved actions.")
            options = [option for path in folder_paths.get_folder_paths('custom_nodes') for option in ('--custom-nodes-path', path)]
            if manager_util.use_unified_resolver and manager_util.dependency_management_enabled:
                options.append('--resolver-runs-next')
            exit_code = run_scheduled_cm_cli('apply-reserved', reserved_actions_path, *options)
        except Exception as e:
            print(e)

        if not os.path.exists(reserved_actions_result_path):
            print("[ComfyUI-Manager] The reserved actions were not carried out, so they stay reserved.")
        else:
            print("[ComfyUI-Manager] A reserved action failed." if exit_code != 0 else "[ComfyUI-Manager] The reserved actions are done.")
            if os.path.exists(reserved_actions_path):  # an apply that could not read them has set them aside
                os.remove(reserved_actions_path)
            script_executed = True


def execute_lazy_install_script(repo_path, executable):
    """Returns what failed, or None."""
    global processed_install

    install_script_path = os.path.join(repo_path, "install.py")
    requirements_path = os.path.join(repo_path, "requirements.txt")
    failed = []

    if os.path.exists(requirements_path) and not _unified_resolver_succeeded:
        # Per-node pip install: only runs if unified resolver is disabled or failed
        print(f"Install: pip packages for '{repo_path}'")

        lines = manager_util.robust_readlines(requirements_path)
        for line in lines:
            install_args = manager_util.pip_install_args(line, cm_global.pip_overrides)
            if install_args and not is_installed(install_args[0]):
                if process_wrap(manager_util.make_pip_cmd(["install", *install_args]), repo_path) != 0:
                    failed.append(f"pip install {' '.join(install_args)}")

    if os.path.exists(install_script_path) and f'{repo_path}/install.py' not in processed_install:
        processed_install.add(f'{repo_path}/install.py')
        print(f"Install: install script for '{repo_path}'")
        install_cmd = [executable, "install.py"]

        new_env = os.environ.copy()
        if 'COMFYUI_FOLDERS_BASE_PATH' not in new_env:
            new_env["COMFYUI_FOLDERS_BASE_PATH"] = comfy_path
        if process_wrap(install_cmd, repo_path, env=new_env) != 0:
            failed.append("install.py")

    return f"{', '.join(failed)} failed at the start; the terminal log has the reason." if failed else None


def execute_lazy_cnr_switch(target, zip_url, from_path, to_path, no_deps, custom_nodes_path, status=''):
    import uuid
    import shutil
    from comfy.cli_args import args

    allow_flagged = default_conf.get('allow_flagged_nodepack_install', '').lower() == 'true'
    if not manager_security.is_cnr_install_allowed(
            status or 'NodeVersionStatusFlagged', allow_flagged, args.listen,
            node_id=target, manager_files_path=manager_files_path):
        if not status:
            logging.error("Cannot execute reserved CNR switch for '%s': stored Registry status is missing. Request the installation again so its current status can be checked.", target)
        else:
            logging.error(manager_security.FLAGGED_NODEPACK_INSTALL_GUIDANCE)
        return False

    # 1. download
    archive_name = f"CNR_temp_{str(uuid.uuid4())}.zip"  # should be unpredictable name - security precaution
    download_path = os.path.join(custom_nodes_path, archive_name)
    try:
        manager_downloader.download_url(zip_url, custom_nodes_path, archive_name)
    except Exception:
        manager_downloader.remove_failed_download(custom_nodes_path, archive_name)
        raise

    try:
        extracted = manager_util.switch_package_files(download_path, from_path)
    finally:
        os.remove(download_path)

    if extracted is None:
        if len(os.listdir(from_path)) == 0:
            shutil.rmtree(from_path)

        print(f'Empty archive file: {target}')
        return False

    if from_path != to_path:
        print(f"'{from_path}' is moved to '{to_path}'")
        shutil.move(from_path, to_path)

    tracking_info_file = os.path.join(to_path, '.tracking')
    with open(tracking_info_file, "w", encoding='utf-8') as file:
        file.write('\n'.join(list(extracted)))

    return True


def execute_startup_script():
    global script_executed
    print("\n#######################################################################")
    print("[ComfyUI-Manager] Starting dependency installation/(de)activation for the extension\n")

    deletable_paths_cache = None

    def deletable_paths():
        nonlocal deletable_paths_cache
        if deletable_paths_cache is None:
            deletable_paths_cache = set()
            for base in folder_paths.get_folder_paths('custom_nodes'):
                for x in os.listdir(base):
                    fullpath = os.path.join(base, x)
                    if os.path.isdir(fullpath) or os.path.islink(fullpath):
                        deletable_paths_cache.add(fullpath)

                for folder in (os.path.join(base, '.disabled'), os.path.join(base, '.disabled', '.trash')):
                    if os.path.isdir(folder):
                        deletable_paths_cache.update(os.path.join(folder, x) for x in os.listdir(folder))

        return deletable_paths_cache

    def execute_lazy_delete(path):
        if not os.path.lexists(path):
            logging.info(f"## ComfyUI-Manager: SKIP-DELETE => '{path}' (already deleted)")
            return True

        # Validate to prevent arbitrary paths from being deleted
        if path not in deletable_paths():
            logging.error(f"## ComfyUI-Manager: The scheduled '{path}' is not a nodepack path, so the deletion has been canceled.")
            return True

        try:
            manager_util.force_rmtree(path)
            logging.info(f"## ComfyUI-Manager: DELETE => '{path}'")
            return True
        except Exception as e:
            logging.error(f"## ComfyUI-Manager: Failed to delete '{path}' ({e}); it is put off to the next start.")
            return False

    executed = set()
    put_off = {}
    put_off_lines = 0
    failed_actions = {}
    deleted_for = {}  # key of the reserved action that left the deletions: whether all of them are done
    # Read each line from the file and convert it to a list using eval
    with open(script_list_path, 'rb') as file:
        for line in file:
            if line in executed:
                continue

            executed.add(line)

            try:
                script = manager_util.parse_install_script_line(line)

                if script[1].startswith('#') and script[1] != '#FORCE':
                    if script[1] == "#LAZY-INSTALL-SCRIPT":
                        failed = execute_lazy_install_script(script[0], script[2])
                        if failed and len(script) > 3:  # the key of the reserved action that left it to the start
                            failed_actions[script[3]] = failed

                    elif script[1] == "#LAZY-CNR-SWITCH-SCRIPT":
                        status = script[8] if len(script) > 8 else ''
                        to_path = script[4]
                        if execute_lazy_cnr_switch(script[0], script[2], script[3], to_path, script[5], script[6], status):
                            execute_lazy_install_script(to_path, script[7])

                    elif script[1] == "#LAZY-DELETE-NODEPACK":
                        deleted = execute_lazy_delete(script[2])
                        if not deleted:
                            put_off.setdefault(script[2], line if line.endswith(b'\n') else line + b'\n')
                            put_off_lines += 1
                        if len(script) > 3:
                            deleted_for[script[3]] = deleted_for.get(script[3], True) and deleted

                elif os.path.exists(script[0]):
                    reinstall = False
                    if script[1] == "#FORCE":
                        del script[1]
                    else:
                        reinstall = manager_util.is_reinstall(script[1:])
                        requirement = manager_util.pip_install_requirement(script[1:])
                        if requirement is not None and is_installed(requirement, reinstall):
                            continue

                    if not reinstall:
                        print(f"\n## ComfyUI-Manager: EXECUTE => {script[1:]}")
                    print(f"\n## Execute management script for '{script[0]}'")

                    new_env = os.environ.copy()
                    if 'COMFYUI_FOLDERS_BASE_PATH' not in new_env:
                        new_env["COMFYUI_FOLDERS_BASE_PATH"] = comfy_path
                    if reinstall:
                        exit_code = manager_util.reinstall(script[1:], lambda cmd: process_wrap(cmd, script[0], env=new_env))
                    else:
                        exit_code = process_wrap(script[1:], script[0], env=new_env)

                    if exit_code != 0:
                        print(f"management script failed: {script[0]}")
                else:
                    print(f"\n## ComfyUI-Manager: CANCELED => {script[1:]}")

            except Exception as e:
                print(f"[ERROR] Failed to execute management script: {line.decode('utf-8', 'replace')} / {e}")

    try:
        if put_off:
            with open(script_list_path + '.tmp', 'wb') as file:
                file.writelines(put_off.values())
            os.replace(script_list_path + '.tmp', script_list_path)
        elif os.path.exists(script_list_path):
            os.remove(script_list_path)
    except OSError as e:
        # no restart: it would carry out the same list again
        logging.error(f"## ComfyUI-Manager: '{script_list_path}' could not be rewritten, so the next start reads it as it is: {e}")
    else:
        if len(executed) > put_off_lines:
            script_executed = True

    # a report of this start or of an earlier one; without one there is nothing to correct
    if (failed_actions or deleted_for) and os.path.exists(reserved_actions_result_path):
        try:
            with open(reserved_actions_result_path, encoding='utf-8') as file:
                report = json.load(file)
            for key, failed in failed_actions.items():
                if key in report['results']:
                    report['results'][key].update(status='error', msg=failed)
            # an uninstall whose deletion the apply put off is done when this start deleted all of it
            for key, deleted in deleted_for.items():
                result = report['results'].get(key)
                if deleted and result is not None and result['kind'] == 'uninstall' and result['status'] == 'error' and key not in failed_actions:
                    result.update(status='success', msg='')
            with open(reserved_actions_result_path + '.tmp', 'w', encoding='utf-8') as file:
                json.dump(report, file, indent=4)
            os.replace(reserved_actions_result_path + '.tmp', reserved_actions_result_path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            logging.error(f"## ComfyUI-Manager: What this start did for {', '.join({**failed_actions, **deleted_for})} could not be written to '{reserved_actions_result_path}': {e}")

    print("\n[ComfyUI-Manager] Startup script completed.")
    print("#######################################################################\n")


# --- Unified dependency resolver: batch resolution at startup ---
# Runs unconditionally when enabled, independent of install-scripts.txt existence.
if manager_util.use_unified_resolver and not manager_util.dependency_management_enabled:
    logging.info("[ComfyUI-Manager] dependency management disabled; skipping unified dependency resolver, installs use per-node pip")
    manager_util.use_unified_resolver = False
elif manager_util.use_unified_resolver:
    try:
        from .common.unified_dep_resolver import (
            UnifiedDepResolver,
            UvNotAvailableError,
            collect_base_requirements,
            collect_node_pack_paths,
        )

        _resolver = UnifiedDepResolver(
            node_pack_paths=collect_node_pack_paths(folder_paths.get_folder_paths('custom_nodes')),
            base_requirements=collect_base_requirements(comfy_path),
            blacklist=set(),
            overrides={},
            downgrade_blacklist=[],
        )
        _result = _resolver.resolve_and_install()
        if _result.success:
            _unified_resolver_succeeded = True
            logging.info("[UnifiedDepResolver] startup batch resolution succeeded")
        else:
            manager_util.use_unified_resolver = False
            logging.warning("[UnifiedDepResolver] startup batch failed: %s, falling back to per-node pip", _result.error)
    except UvNotAvailableError:
        manager_util.use_unified_resolver = False
        logging.warning("[UnifiedDepResolver] uv not available at startup, falling back to per-node pip")
    except Exception as e:
        manager_util.use_unified_resolver = False
        logging.warning("[UnifiedDepResolver] startup error: %s, falling back to per-node pip", e)

# Check if script_list_path exists
if os.path.exists(script_list_path):
    execute_startup_script()


pip_fixer.fix_broken()

del processed_install
del pip_fixer
manager_util.clear_pip_cache()

if script_executed:
    # Restart
    print("[ComfyUI-Manager] Restarting to reapply dependency installation.")

    if '__COMFY_CLI_SESSION__' in os.environ:
        with open(os.path.join(os.environ['__COMFY_CLI_SESSION__'] + '.reboot'), 'w'):
            pass

        print("--------------------------------------------------------------------------\n")
        exit(0)
    else:
        cmds = manager_util.build_restart_command(sys.argv)

        print(f"Command: {cmds}")
        print("--------------------------------------------------------------------------\n")

        # os.execv drops what the streams still hold; ComfyUI's log wrapper does not write through under PYTHONUNBUFFERED
        sys.stdout.flush()
        sys.stderr.flush()
        os.execv(sys.executable, cmds)


def check_windows_event_loop_policy():
    try:
        import configparser
        config = configparser.ConfigParser(strict=False, interpolation=None)
        config.read(manager_config_path)
        default_conf = config['default']

        if 'windows_selector_event_loop_policy' in default_conf and default_conf['windows_selector_event_loop_policy'].lower() == 'true':
            try:
                import asyncio
                import asyncio.windows_events
                asyncio.set_event_loop_policy(asyncio.windows_events.WindowsSelectorEventLoopPolicy())
                print("[ComfyUI-Manager] Windows event loop policy mode enabled")
            except Exception as e:
                print(f"[ComfyUI-Manager] WARN: Windows initialization fail: {e}")
    except Exception:
        pass


if platform.system() == 'Windows':
    check_windows_event_loop_policy()
