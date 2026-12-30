import base64
import hashlib
import hmac
import importlib.util
import sys
import unicodedata
import uuid

import pytest

from manager_test_utils import GLOB_DIR


def load(name, **stand_ins):
    spec = importlib.util.spec_from_file_location(name, GLOB_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    with pytest.MonkeyPatch.context() as while_it_imports:
        for imported, stand_in in stand_ins.items():
            while_it_imports.setitem(sys.modules, imported, stand_in)
        spec.loader.exec_module(module)
    return module


config_writer = load("manager_config_writer")
manager_login = load("manager_login", manager_config_writer=config_writer)
certificate = load("manager_certificate")

ROUNDS = 1000


def b64(data):
    return base64.b64encode(data).decode()


def mac(key, message):
    return hmac.new(key, message, hashlib.sha256).digest()


def first_hash(hash_key, typed):
    return mac(uuid.UUID(hash_key).bytes, unicodedata.normalize('NFKC', typed).encode()).hex()


def scram_keys(password, salt, rounds):
    salted = hashlib.pbkdf2_hmac('sha256', password.encode(), base64.b64decode(salt), rounds)
    client_key = mac(salted, b'Client Key')
    return client_key, hashlib.sha256(client_key).digest(), mac(salted, b'Server Key')


def proof_of(client_key, stored_key, auth_message):
    return b64(bytes(a ^ b for a, b in zip(client_key, mac(stored_key, auth_message.encode()))))


def signed_setup(begun, reset_token, typed):
    _, stored_key, server_key = scram_keys(first_hash(begun['k'], typed), begun['s'], begun['i'])
    signed = f"setup,{begun['k']},{begun['s']},{begun['i']},{b64(stored_key)},{b64(server_key)}"
    return {'hash_key': begun['k'], 'stored_key': b64(stored_key), 'server_key': b64(server_key),
            'signature': b64(mac(reset_token.encode(), signed.encode()))}


CLIENT_FIRST = 'n=manager,r=fyko+d2lbbFgONRv9qkxdawL'


def answer_to(server_first, typed):
    fields = {part[0]: part[2:] for part in server_first.split(',')}
    final = 'c=biws,r=' + fields['r']
    client_key, stored_key, server_key = scram_keys(first_hash(fields['k'], typed), fields['s'], int(fields['i']))
    auth_message = f'{CLIENT_FIRST},{server_first},{final}'
    return {'client_final_no_proof': final, 'proof': proof_of(client_key, stored_key, auth_message)}, 'v=' + b64(mac(server_key, auth_message.encode()))
