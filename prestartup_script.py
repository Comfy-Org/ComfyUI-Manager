import os
import subprocess
import sys
import atexit
import threading
import re
import locale
import platform
import json
import ast
import logging
import traceback

glob_path = os.path.join(os.path.dirname(__file__), "glob")
sys.path.append(glob_path)

import security_check
import manager_util
import cm_global
import manager_downloader
import folder_paths

manager_util.add_python_path_to_env()

import datetime as dt

if hasattr(dt, 'datetime'):
    from datetime import datetime as dt_datetime
    
    def current_timestamp():
        return dt_datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]
else:
    # NOTE: Occurs in some Mac environments.
    import time
    logging.error(f"[ComfyUI-Manager] fallback timestamp mode\n                  datetime module is invalid: '{dt.__file__}'")
    
    def current_timestamp():
        return str(time.time()).split('.')[0]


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
    # legacy env var
    comfy_path = os.environ.get('COMFYUI_PATH')

if comfy_path is None:
    comfy_path = os.path.abspath(os.path.dirname(sys.modules['__main__'].__file__))

if comfy_base_path is None:
    comfy_base_path = comfy_path

sys.__comfyui_manager_register_message_collapse = register_message_collapse
sys.__comfyui_manager_is_import_failed_extension = is_import_failed_extension
cm_global.register_api('cm.register_message_collapse', register_message_collapse)
cm_global.register_api('cm.is_import_failed_extension', is_import_failed_extension)


comfyui_manager_path = os.path.abspath(os.path.dirname(__file__))

custom_nodes_base_path = folder_paths.get_folder_paths('custom_nodes')[0]

# Check for System User API availability (PR #10966)
_has_system_user_api = hasattr(folder_paths, 'get_system_user_directory')

if _has_system_user_api:
    manager_files_path = os.path.abspath(os.path.join(folder_paths.get_user_directory(), '__manager'))
else:
    manager_files_path = os.path.abspath(os.path.join(folder_paths.get_user_directory(), 'default', 'ComfyUI-Manager'))

manager_pip_overrides_path = os.path.join(manager_files_path, "pip_overrides.json")
manager_pip_blacklist_path = os.path.join(manager_files_path, "pip_blacklist.list")
restore_snapshot_path = os.path.join(manager_files_path, "startup-scripts", "restore-snapshot.json")
reserved_actions_path = os.path.join(manager_files_path, "startup-scripts", "reserved-actions.json")
reserved_actions_result_path = os.path.join(manager_files_path, "reserved-actions-result.json")
manager_config_path = os.path.join(manager_files_path, 'config.ini')

cm_cli_path = os.path.join(comfyui_manager_path, "cm-cli.py")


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

def check_file_logging():
    global enable_file_logging
    if 'file_logging' in default_conf and default_conf['file_logging'].lower() == 'false':
        enable_file_logging = False

def set_git_executable():
    # GitPython reads this when it is imported, so that a git that is not on PATH can be named
    # read as written: a path of Windows may hold a `%`, which the parser takes as the start of a reference
    git_exe = default_conf.get('git_exe', '', raw=True) if 'git_exe' in default_conf else ''
    if git_exe != '' and _has_system_user_api:
        git_exe = manager_util.find_git_executable(git_exe)
        if git_exe is not None:
            os.environ['GIT_PYTHON_GIT_EXECUTABLE'] = git_exe

def check_strip_ansi_file_logging():
    global strip_ansi_file_logging
    if 'strip_ansi_file_logging' in default_conf and default_conf['strip_ansi_file_logging'].lower() == 'false':
        strip_ansi_file_logging = False


read_config()
set_git_executable()
read_uv_mode()
security_check.security_check()
check_file_logging()
check_strip_ansi_file_logging()

cm_global.pip_overrides = {}

if _has_system_user_api and os.path.exists(manager_pip_overrides_path):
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
    # Covers SGR colors (\x1b[31m, \x1b[0m, \x1b[1;32m), private modes (\x1b[?25l),
    # cursor moves and erase codes (\x1b[2J, \x1b[0K). It never matches a real '\n',
    # so line structure/timestamps are untouched. Self-contained on purpose -- we do
    # NOT route this through colorama, which is the exact dependency that proved
    # unreliable in issue #3259.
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
            # The exact bytes that go to the disk log. When strip_ansi_file_logging
            # is on, ANSI escape sequences are removed so the file is plain and
            # readable. This is the ONLY place the file content diverges from what
            # the console receives -- the console path below always uses the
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


def ensure_dependencies():
    requirements_path = os.path.join(os.path.dirname(__file__), "requirements.txt")
    try:
        import git     # noqa: F401
        import toml    # noqa: F401
        import rich    # noqa: F401
        import chardet # noqa: F401
        from importlib.metadata import version
        from packaging.requirements import Requirement

        # Check the declared version before loading the native extension, so an
        # older nh3 can be upgraded without loading its binary into this process.
        with open(requirements_path) as requirements:
            for line in requirements:
                line = re.split(r'\s+#', line.strip(), maxsplit=1)[0]
                if not line or line.startswith(('#', '-')):
                    continue
                nh3_requirement = Requirement(line)
                if nh3_requirement.name.lower() == 'nh3':
                    break
            else:
                raise ValueError('requirements.txt does not declare nh3')
        if version('nh3') not in nh3_requirement.specifier:
            raise ModuleNotFoundError(str(nh3_requirement))
        import nh3     # noqa: F401
    except ModuleNotFoundError:
        print("## ComfyUI-Manager: installing dependencies.")
        try:
            subprocess.check_output(manager_util.make_pip_cmd(['install', '-r', requirements_path]))
        except subprocess.CalledProcessError:
            print("## [ERROR] ComfyUI-Manager: Attempting to reinstall dependencies using an alternative method.")
            try:
                subprocess.check_output(manager_util.make_pip_cmd(['install', '--user', '-r', requirements_path]))
            except subprocess.CalledProcessError:
                print("## [ERROR] ComfyUI-Manager: Failed to install required packages in the correct Python environment. Please install requirements.txt manually in the appropriate environment. (You can seek help at https://app.element.io/#/room/%23comfyui_space%3Amatrix.org)")

    try:
        print("## ComfyUI-Manager: installing dependencies done.")
    except:
        # maybe we should sys.exit() here? there is at least two screens worth of error messages still being pumped after our error messages
        print("## [ERROR] ComfyUI-Manager: GitPython package seems to be installed, but failed to load somehow. Make sure you have a working git client installed")

ensure_dependencies()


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
    except:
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
# Use manager_files_path for consistency (fixes path inconsistency bug)
script_list_path = os.path.join(manager_files_path, "startup-scripts", "install-scripts.txt")
pip_fixer = manager_util.PIPFixer(manager_util.get_installed_packages(), comfy_path, manager_files_path if _has_system_user_api else None)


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


def cm_cli_output(stream, prefix):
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


def run_cm_cli(command, path, *options):
    new_env = os.environ.copy()
    if 'COMFYUI_PATH' not in new_env:
        new_env["COMFYUI_PATH"] = os.path.dirname(folder_paths.__file__)
    if 'COMFYUI_FOLDERS_BASE_PATH' not in new_env:
        new_env["COMFYUI_FOLDERS_BASE_PATH"] = comfy_path

    from comfy.cli_args import args as comfy_args

    allow_flagged = default_conf.get('allow_flagged_nodepack_install', '').lower() == 'true'
    new_env['_COMFYUI_MANAGER_CNR_ALLOW_FLAGGED'] = str(
        allow_flagged or manager_util.is_loopback_listener(comfy_args.listen)
    ).lower()
    cmd_str = [sys.executable, cm_cli_path, command, path, '--user-directory', folder_paths.get_user_directory(), *options]
    return process_wrap(cmd_str, custom_nodes_base_path, handler=cm_cli_output, env=new_env)


if not _has_system_user_api:
    if os.path.exists(restore_snapshot_path):
        print("[ComfyUI-Manager] Snapshot restore blocked on old ComfyUI version.")
elif os.path.exists(restore_snapshot_path):
    try:
        print("[ComfyUI-Manager] Restore snapshot.")
        exit_code = run_cm_cli('restore-snapshot', restore_snapshot_path, '--restore-to', custom_nodes_base_path)

        if exit_code != 0:
            print("[ComfyUI-Manager] Restore snapshot failed.")
        else:
            print("[ComfyUI-Manager] Restore snapshot done.")

    except Exception as e:
        print(e)
        print("[ComfyUI-Manager] Restore snapshot failed.")

    os.remove(restore_snapshot_path)


script_executed = False

if not _has_system_user_api:
    if os.path.exists(reserved_actions_path):
        with open(reserved_actions_path, 'rb') as file:
            reserved_actions = file.read()
        try:
            run_cm_cli('apply-reserved', reserved_actions_path, '--comfyui-update-only')
        except Exception as e:
            print(e)

        if not os.path.exists(reserved_actions_path):
            script_executed = True
        else:
            with open(reserved_actions_path, 'rb') as file:
                script_executed = file.read() != reserved_actions
            print("[ComfyUI-Manager] Reserved nodepack actions blocked on old ComfyUI version.")
elif os.path.exists(reserved_actions_path):
    try:
        if os.path.exists(reserved_actions_result_path):
            os.remove(reserved_actions_result_path)
    except OSError as e:
        # a report left in place would be read as the report of this start
        print(f"[ComfyUI-Manager] The report of an earlier start cannot be removed, so the reserved nodepack actions are not carried out and stay reserved: {e}")
    else:
        exit_code = None
        try:
            print("[ComfyUI-Manager] Carrying out the reserved nodepack actions.")
            folders = [option for path in folder_paths.get_folder_paths('custom_nodes') for option in ('--custom-nodes-path', path)]
            exit_code = run_cm_cli('apply-reserved', reserved_actions_path, *folders)
        except Exception as e:
            print(e)

        if not os.path.exists(reserved_actions_result_path):
            print("[ComfyUI-Manager] The reserved nodepack actions were not carried out, so they stay reserved.")
        else:
            print("[ComfyUI-Manager] Some reserved nodepack actions failed." if exit_code != 0 else "[ComfyUI-Manager] Reserved nodepack actions done.")
            if os.path.exists(reserved_actions_path):  # an apply that could not read them has set them aside
                os.remove(reserved_actions_path)
            script_executed = True


def execute_lazy_install_script(repo_path, executable):
    global processed_install

    install_script_path = os.path.join(repo_path, "install.py")
    requirements_path = os.path.join(repo_path, "requirements.txt")

    if os.path.exists(requirements_path):
        print(f"Install: pip packages for '{repo_path}'")

        lines = manager_util.robust_readlines(requirements_path)
        for line in lines:
            install_args = manager_util.pip_install_args(line, cm_global.pip_overrides)
            if install_args and not is_installed(install_args[0]):
                process_wrap(manager_util.make_pip_cmd(["install", *install_args]), repo_path)

    if os.path.exists(install_script_path) and f'{repo_path}/install.py' not in processed_install:
        processed_install.add(f'{repo_path}/install.py')
        print(f"Install: install script for '{repo_path}'")
        install_cmd = [executable, "install.py"]

        new_env = os.environ.copy()
        if 'COMFYUI_FOLDERS_BASE_PATH' not in new_env:
            new_env["COMFYUI_FOLDERS_BASE_PATH"] = comfy_path
        process_wrap(install_cmd, repo_path, env=new_env)


def execute_lazy_cnr_switch(target, zip_url, from_path, to_path, no_deps, custom_nodes_path, status=''):
    import uuid
    import shutil
    from comfy.cli_args import args

    allow_flagged = default_conf.get('allow_flagged_nodepack_install', '').lower() == 'true'
    if not manager_util.is_cnr_install_allowed(status or 'NodeVersionStatusFlagged', allow_flagged, args.listen):
        if not status:
            logging.error("Cannot execute reserved CNR switch for '%s': stored Registry status is missing. Request the installation again so its current status can be checked.", target)
        else:
            logging.error(manager_util.FLAGGED_NODEPACK_INSTALL_GUIDANCE)
        return False

    if from_path != to_path and os.path.lexists(to_path):
        logging.error("Cannot execute reserved CNR switch for '%s': '%s' is already there.", target, to_path)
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

                disabled = os.path.join(base, '.disabled')
                if os.path.isdir(disabled):
                    deletable_paths_cache.update(os.path.join(disabled, x) for x in os.listdir(disabled))

        return deletable_paths_cache

    def execute_lazy_delete(path):
        if not os.path.lexists(path):
            logging.info(f"## ComfyUI-Manager: SKIP-DELETE => '{path}' (already deleted)")
            return

        # Validate to prevent arbitrary paths from being deleted
        if path not in deletable_paths():
            logging.error(f"## ComfyUI-Manager: The scheduled '{path}' is not a nodepack path, so the deletion has been canceled.")
            return

        try:
            manager_util.force_rmtree(path)
            logging.info(f"## ComfyUI-Manager: DELETE => '{path}'")
        except Exception as e:
            logging.error(f"## ComfyUI-Manager: Failed to delete '{path}' ({e}); it is put off to the next start.")
            return False

    executed = set()
    put_off = {}
    deleted_for = {}  # key of the reserved action that put the deletions off: whether all of them are done
    # Read each line from the file and convert it to a list using eval
    with open(script_list_path, 'r', encoding="UTF-8", errors="ignore") as file:
        for line in file:
            if line in executed:
                continue

            executed.add(line)

            try:
                script = ast.literal_eval(line)

                if script[1].startswith('#') and script[1] != '#FORCE':
                    if script[1] == "#LAZY-INSTALL-SCRIPT":
                        execute_lazy_install_script(script[0], script[2])

                    elif script[1] == "#LAZY-CNR-SWITCH-SCRIPT":
                        status = script[8] if len(script) > 8 else ''
                        to_path = script[4]
                        if execute_lazy_cnr_switch(script[0], script[2], script[3], to_path, script[5], script[6], status):
                            execute_lazy_install_script(to_path, script[7])

                    elif script[1] == "#LAZY-DELETE-NODEPACK":
                        deleted = execute_lazy_delete(script[2]) is not False
                        if not deleted:
                            put_off.setdefault(script[2], line if line.endswith('\n') else line + '\n')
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
                print(f"[ERROR] Failed to execute management script: {line} / {e}")

    if os.path.exists(script_list_path):
        try:
            if put_off:
                with open(script_list_path + '.tmp', 'w', encoding="UTF-8") as file:
                    file.writelines(put_off.values())
                os.replace(script_list_path + '.tmp', script_list_path)
            else:
                os.remove(script_list_path)
        except OSError as e:
            # a restart would carry out the same list again
            logging.error(f"## ComfyUI-Manager: '{script_list_path}' could not be rewritten, so the next start reads it as it is: {e}")
        else:
            if len(executed) > len(put_off):
                script_executed = True

    # an uninstall whose deletion the apply put off is done when this start deleted all of it
    done = [key for key, deleted in deleted_for.items() if deleted]
    if done and os.path.exists(reserved_actions_result_path):
        try:
            with open(reserved_actions_result_path, encoding='utf-8') as file:
                report = json.load(file)
            for key in done:
                result = report['results'].get(key)
                if result is not None and result['kind'] == 'uninstall' and result['status'] == 'error':
                    result.update(status='success', msg='')
            with open(reserved_actions_result_path + '.tmp', 'w', encoding='utf-8') as file:
                json.dump(report, file, indent=4)
            os.replace(reserved_actions_result_path + '.tmp', reserved_actions_result_path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            logging.error(f"## ComfyUI-Manager: What this start deleted for {', '.join(done)} could not be written to '{reserved_actions_result_path}': {e}")

    print("\n[ComfyUI-Manager] Startup script completed.")
    print("#######################################################################\n")


# Check if script_list_path exists
# Block startup-scripts on old ComfyUI (security measure)
if not _has_system_user_api:
    if os.path.exists(script_list_path):
        print("[ComfyUI-Manager] Startup scripts blocked on old ComfyUI version.")
elif os.path.exists(script_list_path):
    execute_startup_script()

if _has_system_user_api and os.path.exists(os.path.join(folder_paths.get_user_directory(), 'default', 'ComfyUI-Manager', 'config.ini')):
    print("[ComfyUI-Manager] The legacy config.ini is still there: installing the requirements of ComfyUI.")
    execute_lazy_install_script(comfy_path, sys.executable)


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

        print(f"Command: {cmds}", flush=True)
        print("--------------------------------------------------------------------------\n")

        # os.execv drops what the streams still buffer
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
