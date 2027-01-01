"""The login with a password is SCRAM-SHA-256 (RFC 5802 and RFC 7677). What SCRAM takes as the password is the first hash of the
typed text: the hex of HMAC-SHA256(hash key, text), with a hash key that is made anew whenever a password is set.
The browser computes all of it (js/login-client.js), the slow part included. So the server never gets the typed
text or its first hash, and what it keeps cannot be used to log in.

Whoever knows login_reset_token of config.ini may set the password. The browser signs the new record with the
token and does not send the token.
"""
import base64
import configparser
import hashlib
import hmac
import math
import os
import secrets
import time
import uuid
from enum import Enum
from typing import NamedTuple, Optional

from manager_config_writer import clear_reset_token, login_session_in_broken_config, staged_private_file

PASSWORD_FILE = 'login.password'
ACCOUNTS_FILE = 'allowed_comfy_accounts.list'

ROUNDS = 600_000
TOKEN_MIN = 8
CHALLENGE_SECONDS = 60
SETUP_SECONDS = 300
PENDING_MAX = 1000
SESSION_SECONDS = 7 * 24 * 60 * 60
FREE_TRIES = 2
LONGEST_WAIT = 300


class SessionRule(Enum):
    DISABLE = 'disable'
    ALWAYS = 'always'
    NON_LOOPBACK = 'non-loopback'
    INVALID = 'invalid'


class NoList(Enum):
    ABSENT = 'absent'
    UNREADABLE = 'unreadable'


def read_allowed_accounts(path):
    try:
        with open(path, encoding='utf-8-sig') as file:
            contents = file.read()
    except FileNotFoundError:
        is_dangling_link = os.path.islink(path)
        return NoList.UNREADABLE if is_dangling_link else NoList.ABSENT
    except (OSError, UnicodeError):
        return NoList.UNREADABLE
    is_utf_16_without_bom = '\x00' in contents
    if is_utf_16_without_bom:
        return NoList.UNREADABLE
    entries = (line.split('#', 1)[0].strip().lower() for line in contents.split('\n'))
    return frozenset(entry for entry in entries if entry)


class Refused(Exception):
    def __init__(self, status, error, **more):
        super().__init__(error)
        self.status = status
        self.answer = {'error': error, **more}


def why_off(rule, accounts):
    if rule is SessionRule.INVALID:
        return Refused(403, 'login_session_invalid')
    if accounts is NoList.ABSENT:
        return None
    if rule is SessionRule.DISABLE:
        return Refused(403, 'login_cannot_be_disabled')
    if accounts is NoList.UNREADABLE:
        return Refused(403, 'allowed_accounts_unreadable')
    return None


def refusal(rule, files_protected, https, loopback, logged_in, accounts=NoList.ABSENT, missing_packages=()):
    off = why_off(rule, accounts)
    if off is not None:
        return off
    if rule is SessionRule.DISABLE or rule is SessionRule.NON_LOOPBACK and loopback:
        return None
    if not files_protected:
        return Refused(403, 'login_requires_newer_comfyui')
    if missing_packages:
        return Refused(403, 'login_requires_packages')
    if not https:
        return Refused(403, 'login_requires_https')
    if logged_in:
        return None
    if not accounts:
        return Refused(403, 'no_allowed_account')
    return Refused(401, 'login_required')


def read_config_item(config_path, key):
    config = configparser.ConfigParser(strict=False, interpolation=None)
    config.read(config_path)
    return config.get('default', key, fallback=None)


def read_login_session(config_path):
    try:
        value = read_config_item(config_path, 'login_session')
    except (configparser.Error, UnicodeDecodeError):
        value = None
    return value if value is not None else login_session_in_broken_config(config_path)


def is_network_off(config_path):
    try:
        network_mode = read_config_item(config_path, 'network_mode')
    except (configparser.Error, UnicodeDecodeError):
        return False
    return network_mode is not None and network_mode.strip().lower() == 'offline'


def session_rule(login_session):
    if login_session is None:
        return SessionRule.DISABLE
    try:
        return SessionRule(login_session.strip().lower())
    except ValueError:
        return SessionRule.INVALID


def is_usable_token(token):
    # config.ini keeps no spaces at the ends of a value, and is read in the encoding of the system
    return len(token) >= TOKEN_MIN and token.isascii() and token.isprintable() and token == token.strip()


def _mac(key, message):
    return hmac.new(key, message, hashlib.sha256).digest()


def _b64(data):
    return base64.b64encode(data).decode()


def _sha256_from(text):
    data = base64.b64decode(text, validate=True)
    if len(data) != 32:
        raise ValueError('not a SHA-256 value')
    return data


class PasswordRecord(NamedTuple):
    hash_key: str
    rounds: int
    salt: bytes
    stored_key: bytes
    server_key: bytes

    @classmethod
    def parse(cls, line):
        scheme, hash_key, rounds, salt, stored_key, server_key = line.strip().split('$')
        if scheme != 'scram-sha-256':
            raise ValueError('not a record of scram-sha-256')
        return cls(hash_key, int(rounds), base64.b64decode(salt), _sha256_from(stored_key), _sha256_from(server_key))

    def line(self):
        return '$'.join(('scram-sha-256', self.hash_key, str(self.rounds), _b64(self.salt), _b64(self.stored_key), _b64(self.server_key)))


def verify_proof(record, auth_message, proof):
    """The signature of the server (RFC 5802, section 3), or None when the client does not know the password."""
    client_key = bytes(a ^ b for a, b in zip(proof, _mac(record.stored_key, auth_message)))
    if not hmac.compare_digest(hashlib.sha256(client_key).digest(), record.stored_key):
        return None
    return _mac(record.server_key, auth_message)


def setup_message(hash_key, salt, stored_key, server_key):
    return f'setup,{hash_key},{salt},{ROUNDS},{stored_key},{server_key}'.encode()


class Pending:
    def __init__(self, seconds):
        self.seconds = seconds
        self.items = {}

    def add(self, key, value):
        self._prune()
        self.items[key] = (time.monotonic() + self.seconds, value)

    def _prune(self):
        now = time.monotonic()
        self.items = {key: (until, value) for key, (until, value) in self.items.items() if now < until}
        while len(self.items) >= PENDING_MAX:
            oldest = next(iter(self.items))
            del self.items[oldest]

    def take(self, key):
        until, value = self.items.pop(key, (0, None))
        return value if time.monotonic() < until else None


class WrongTries:
    def __init__(self):
        self.clear()

    def clear(self):
        self.count = 0
        self.until = 0.0

    def add(self):
        self.count += 1
        if self.count > FREE_TRIES:
            self.until = time.monotonic() + min(2 ** (self.count - FREE_TRIES - 1), LONGEST_WAIT)

    def wait(self):
        return max(0, math.ceil(self.until - time.monotonic()))

    def check(self):
        if self.wait():
            raise Refused(429, 'too_many_attempts', retry_after=self.wait())


class Session(NamedTuple):
    expiry: float
    account: Optional[str]


class Sessions:
    def __init__(self):
        self.live = {}

    def _session(self, token):
        session = self.live.get(token)
        return session if session is not None and time.time() < session.expiry else None

    def end_all(self):
        self.live.clear()

    def issue(self, account=None):
        token = secrets.token_urlsafe(32)
        self.live[token] = Session(time.time() + SESSION_SECONDS, account)
        return token

    def log_out(self, token):
        session = self._session(token)
        if session is not None:
            self.live = {token: other for token, other in self.live.items() if other.account != session.account}

    def is_valid(self, token):
        return self._session(token) is not None


class Login:
    def __init__(self, rule, files_protected, https, config_path, folder, accounts=NoList.ABSENT, missing_packages=()):
        self.rule = rule
        self.files_protected = files_protected
        self.https = https
        self.config_path = config_path
        self.password_path = os.path.join(folder, PASSWORD_FILE)
        self.accounts_path = os.path.join(folder, ACCOUNTS_FILE)
        self.accounts = accounts
        self.is_by_account = accounts is not NoList.ABSENT
        self.missing_packages = missing_packages
        self.sessions = Sessions()
        self.wrong_tries = WrongTries()
        self.challenges = Pending(CHALLENGE_SECONDS)
        self.setups = Pending(SETUP_SECONDS)

    def refusal(self, loopback, logged_in):
        return refusal(self.rule, self.files_protected, self.https, loopback, logged_in, self.accounts, self.missing_packages)

    def refusal_of_password(self, loopback):
        if self.is_by_account and self.files_protected:
            return why_off(self.rule, self.accounts) or Refused(409, 'password_login_off')
        return self.refusal(loopback, logged_in=True)

    def allowed_accounts(self):
        if isinstance(self.accounts, NoList):
            return self.accounts.value
        return 'some' if self.accounts else 'none'

    def is_accounts_file_writable(self):
        try:
            # os.access does not see the permissions of Windows, and no mode stops root
            with open(self.accounts_path, 'r+b') as file:
                return bool(os.fstat(file.fileno()).st_mode & 0o222)
        except OSError:
            return False

    def record(self):
        try:
            with open(self.password_path, encoding='ascii') as file:
                return PasswordRecord.parse(file.read())
        except (FileNotFoundError, ValueError):
            return None

    def read_reset_token(self):
        try:
            token = read_config_item(self.config_path, 'login_reset_token') or ''
        except (configparser.Error, UnicodeDecodeError):
            return None
        return token if is_usable_token(token) else None

    def _spend_reset_token(self):
        try:
            clear_reset_token(self.config_path)
        except OSError:
            raise Refused(500, 'config_not_writable')

    def challenge(self, client_first_bare):
        self.wrong_tries.check()
        record = self.record()
        if record is None:
            raise Refused(409, 'no_password')
        client_nonce = dict(part.split('=', 1) for part in client_first_bare.split(','))['r']
        nonce = client_nonce + _b64(secrets.token_bytes(18))
        server_first = f'r={nonce},s={_b64(record.salt)},i={record.rounds},k={record.hash_key}'
        self.challenges.add(f'c=biws,r={nonce}', (record, f'{client_first_bare},{server_first}'))
        return server_first

    def log_in(self, client_final_no_proof, proof):
        self.wrong_tries.check()
        pending = self.challenges.take(client_final_no_proof)
        if pending is None:
            raise Refused(409, 'no_challenge')
        record, messages = pending
        signature = verify_proof(record, f'{messages},{client_final_no_proof}'.encode(), _sha256_from(proof))
        if signature is None:
            raise self._wrong('invalid_password')
        self.wrong_tries.clear()
        return f'v={_b64(signature)}'

    def begin_setup(self):
        self.wrong_tries.check()
        if self.read_reset_token() is None:
            raise Refused(409, 'no_reset_token')
        hash_key, salt = str(uuid.uuid4()), secrets.token_bytes(16)
        self.setups.add(hash_key, salt)
        return {'k': hash_key, 's': _b64(salt), 'i': ROUNDS}

    def finish_setup(self, hash_key, stored_key, server_key, signature):
        self.wrong_tries.check()
        salt = self.setups.take(hash_key)
        if salt is None:
            raise Refused(409, 'no_setup')
        record = PasswordRecord(hash_key, ROUNDS, salt, _sha256_from(stored_key), _sha256_from(server_key))
        token = self.read_reset_token()
        if token is None:
            raise Refused(409, 'no_reset_token')
        expected = _mac(token.encode(), setup_message(hash_key, _b64(salt), stored_key, server_key))
        if not hmac.compare_digest(expected, _sha256_from(signature)):
            raise self._wrong('wrong_reset_token')

        try:
            with staged_private_file(self.password_path, record.line() + '\n'):
                self._spend_reset_token()
        except OSError:
            raise Refused(500, 'login_files_not_writable')
        self.challenges.items.clear()
        self.wrong_tries.clear()
        self.sessions.end_all()

    def _wrong(self, error):
        self.wrong_tries.add()
        wait = self.wrong_tries.wait()
        return Refused(401, error, **({'retry_after': wait} if wait else {}))
