import json
import logging
import os
import tempfile
import threading
from datetime import datetime, timezone
from typing import NamedTuple

from . import context

FILE_NAME = 'reserved-actions.json'
RESULT_FILE_NAME = 'reserved-actions-result.json'
KINDS = ('install', 'reinstall', 'uninstall', 'update', 'fix', 'enable', 'disable', 'update-comfyui', 'switch-comfyui')
# no nodepack key has a '/'
COMFYUI_KEY = '/comfyui'


class Plan(NamedTuple):
    kind: str
    params: dict
    found: object = None
    result = True


lock = threading.Lock()
reserved = {}
synced_file_state = None


def file_path():
    return os.path.join(context.manager_startup_script_path, FILE_NAME)


def result_path():
    return os.path.join(context.manager_files_path, RESULT_FILE_NAME)


def read(path):
    with open(path, encoding='utf-8') as file:
        content = json.load(file)
    if content['version'] != 1:
        raise ValueError(f"unknown version {content['version']!r}")
    actions = {action['key']: {'kind': action['kind'], 'params': dict(action['params'])} for action in content['actions']}
    if any(action['kind'] not in KINDS for action in actions.values()):
        raise ValueError('unknown kind')
    return actions


def write_json(path, obj):
    fd, temp_path = tempfile.mkstemp(dir=os.path.dirname(path), prefix=os.path.basename(path), suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as file:
            json.dump(obj, file, indent=4)
        os.replace(temp_path, path)
    except BaseException:
        os.remove(temp_path)
        raise


def file_state():
    try:
        stat = os.stat(file_path())
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def follow_file():
    global reserved, synced_file_state
    state = file_state()
    if state == synced_file_state:
        return

    synced_file_state = state
    if state is None:
        reserved = {}
        return

    try:
        reserved = read(file_path())
    except (OSError, ValueError, KeyError, TypeError) as e:
        logging.error(f"[ComfyUI-Manager] The reserved actions in '{file_path()}' could not be read: {e}")
        reserved = {}


def save(actions):
    global reserved, synced_file_state
    path = file_path()
    if actions:
        write_json(path, {'version': 1, 'actions': [{'key': key, **action} for key, action in actions.items()]})
    elif os.path.exists(path):
        os.remove(path)
    reserved = actions
    synced_file_state = file_state()


def load():
    with lock:
        follow_file()


def request(key, outcome):
    with lock:
        follow_file()
        if isinstance(outcome, Plan):
            actions = {k: v for k, v in reserved.items() if k != key}
            actions[key] = {'kind': outcome.kind, 'params': outcome.params}
        elif outcome.result and key in reserved:
            actions = {k: v for k, v in reserved.items() if k != key}
        else:
            return False
        save(actions)
        return True


def cancel(key):
    with lock:
        follow_file()
        if key not in reserved:
            return False
        save({k: v for k, v in reserved.items() if k != key})
        return True


def view():
    with lock:
        follow_file()
        return {key: {'kind': action['kind'], 'version': action['params'].get('version') if action['kind'] in ('install', 'reinstall', 'enable', 'switch-comfyui') else None}
                for key, action in reserved.items()}


def write_results(results):
    write_json(result_path(), {'applied_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'results': results})


def last_apply():
    try:
        with open(result_path(), encoding='utf-8') as file:
            report = json.load(file)
        applied_at, results = report['applied_at'], report['results']
        if not isinstance(applied_at, str) or not isinstance(results, dict):
            raise TypeError('not a report of an apply')
        return applied_at, results
    except FileNotFoundError:
        return None, {}
    except (OSError, ValueError, KeyError, TypeError) as e:
        logging.error(f"[ComfyUI-Manager] '{result_path()}' could not be read: {e}")
        return None, {}


load()
