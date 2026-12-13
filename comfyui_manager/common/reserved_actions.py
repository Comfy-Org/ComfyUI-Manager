import json
import logging
import os
import tempfile
import threading
from datetime import datetime, timezone
from typing import NamedTuple

from . import context

FILE_NAME = 'reserved-actions.json'
UNREADABLE_FILE_NAME = 'reserved-actions.unreadable.json'
RESULT_FILE_NAME = 'reserved-actions-result.json'
KINDS = ('install', 'reinstall', 'uninstall', 'update', 'fix', 'enable', 'disable', 'update-comfyui', 'switch-comfyui')
COMFYUI_KEY = '/comfyui'


class Plan(NamedTuple):
    kind: str
    params: dict
    found: object = None
    result = True


lock = threading.Lock()
reserved = {}
synced_file_state = None
read_error = None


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
    global reserved, synced_file_state, read_error
    state = file_state()
    if state == synced_file_state and read_error is None:
        return

    synced_file_state = state
    read_error = None
    if state is None:
        reserved = {}
        return

    try:
        reserved = read(file_path())
    except (OSError, ValueError, KeyError, TypeError) as e:
        if str(e) != str(read_error):
            logging.error(f"[ComfyUI-Manager] The reserved actions in '{file_path()}' could not be read, so the next start sets them aside: {e}")
        reserved, read_error = {}, e


def refuse_to_write_over_an_unreadable_file():
    """What cannot be read is left for the next start, which sets it aside and reports it."""
    if read_error is not None:
        raise ValueError(f"The scheduled actions in '{FILE_NAME}' cannot be read, so nothing is scheduled or canceled until the next start sets them aside: {read_error}")


def set_aside(path):
    """Move a reservation file that cannot be read out of the way, under a name that says so, and return that name."""
    os.replace(path, os.path.join(os.path.dirname(path), UNREADABLE_FILE_NAME))
    return UNREADABLE_FILE_NAME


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


def request(key, outcome, keep_scheduled=False):
    """Write the outcome of a request for key. With keep_scheduled, leave an action already scheduled for key as it is."""
    with lock:
        follow_file()
        refuse_to_write_over_an_unreadable_file()
        if keep_scheduled and key in reserved:
            return {}
        if isinstance(outcome, Plan):
            actions = {k: v for k, v in reserved.items() if k != key}
            actions[key] = {'kind': outcome.kind, 'params': outcome.params}
            change = {'scheduled': outcome.kind}
        elif outcome.result and key in reserved:
            actions = {k: v for k, v in reserved.items() if k != key}
            change = {'canceled': reserved[key]['kind']}
        else:
            return {}
        save(actions)
        return change


def scheduled(key):
    with lock:
        follow_file()
        return reserved.get(key)


def cancel(key, action):
    """Cancel the action scheduled for key while it is still the given action."""
    with lock:
        follow_file()
        refuse_to_write_over_an_unreadable_file()
        if key not in reserved or reserved[key] != action:
            return False
        save({k: v for k, v in reserved.items() if k != key})
        return True


def view():
    with lock:
        follow_file()
        return {key: {'kind': action['kind'], 'version': action['params'].get('version') if action['kind'] in ('install', 'reinstall', 'enable', 'switch-comfyui') else None}
                for key, action in reserved.items()}


def write_results(results, unreadable=None):
    """unreadable: {'file', 'reason'} of reservations that could not be read and were set aside instead of carried out."""
    write_json(result_path(), {'applied_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'results': results,
                               **({'unreadable': unreadable} if unreadable else {})})


def last_apply():
    try:
        with open(result_path(), encoding='utf-8') as file:
            report = json.load(file)
        applied_at, results, unreadable = report['applied_at'], report['results'], report.get('unreadable')
        if not isinstance(applied_at, str) or not isinstance(results, dict):
            raise TypeError('not a report of an apply')
        return applied_at, results, unreadable
    except FileNotFoundError:
        return None, {}, None
    except (OSError, ValueError, KeyError, TypeError) as e:
        logging.error(f"[ComfyUI-Manager] '{result_path()}' could not be read: {e}")
        return None, {}, None


load()
