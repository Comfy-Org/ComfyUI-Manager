import base64
import os
import stat
import sys
from collections import namedtuple
from types import SimpleNamespace

import pytest

from login_testutil import CLIENT_FIRST, ROUNDS, answer_to, b64, first_hash, manager_login, scram_keys, signed_setup

PasswordRecord, Refused, SessionRule = manager_login.PasswordRecord, manager_login.Refused, manager_login.SessionRule
refusal, session_rule, verify_proof = manager_login.refusal, manager_login.session_rule, manager_login.verify_proof

TOKEN = 'a-token-of-mine'
PASSWORD = 'open sesame'


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def time(self):
        return self.now

    monotonic = time


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(manager_login, 'time', clock)
    return clock


@pytest.fixture
def config(tmp_path):
    path = tmp_path / 'config.ini'

    def write(text):
        path.write_text(text, encoding='utf-8')
        return path

    write(f'[default]\n# mine\nlogin_session = always\nlogin_reset_token = {TOKEN}\nuse_uv = True\n')
    return SimpleNamespace(path=path, write=write, text=lambda: path.read_text(encoding='utf-8'))


@pytest.fixture
def start(config, tmp_path, monkeypatch, clock):
    monkeypatch.setattr(manager_login, 'ROUNDS', ROUNDS)
    return lambda: manager_login.Login(SessionRule.ALWAYS, True, True, str(config.path), str(tmp_path))


@pytest.fixture
def login(start):
    return start()


def set_password(login, typed=PASSWORD, token=TOKEN):
    login.finish_setup(**signed_setup(login.begin_setup(), token, typed))


def log_in(login, typed=PASSWORD):
    sent, expected = answer_to(login.challenge(CLIENT_FIRST), typed)
    assert login.log_in(**sent) == expected
    return sent


def refused(act, *args, **kwargs):
    with pytest.raises(Refused) as caught:
        act(*args, **kwargs)
    return caught.value.answer


@pytest.mark.parametrize('value, rule', [
    (None, SessionRule.DISABLE), ('disable', SessionRule.DISABLE), ('Disable', SessionRule.DISABLE), ('always', SessionRule.ALWAYS), (' AlWays ', SessionRule.ALWAYS),
    ('non-loopback', SessionRule.NON_LOOPBACK), ('Non-Loopback ', SessionRule.NON_LOOPBACK),
    ('alwyas', SessionRule.INVALID), ('none', SessionRule.INVALID), ('password', SessionRule.INVALID), ('non_loopback', SessionRule.INVALID), ('', SessionRule.INVALID),
])
def test_the_rule_of_a_login_session(value, rule):
    assert session_rule(value) is rule


WRONG_VALUE, NEEDS_HTTPS, NEEDS_LOGIN = (403, 'login_session_invalid'), (403, 'login_requires_https'), (401, 'login_required')
NEEDS_NEWER_COMFYUI = (403, 'login_requires_newer_comfyui')
Answers = namedtuple('Answers', 'http http_with_session https https_with_session')


def in_every_case(answer):
    return Answers(http=answer, http_with_session=answer, https=answer, https_with_session=answer)


ONLY_A_SESSION_OVER_HTTPS = Answers(http=NEEDS_HTTPS, http_with_session=NEEDS_HTTPS, https=NEEDS_LOGIN, https_with_session=None)
REFUSALS = {
    (SessionRule.DISABLE, 'loopback'): in_every_case(None),
    (SessionRule.DISABLE, 'elsewhere'): in_every_case(None),
    (SessionRule.ALWAYS, 'loopback'): ONLY_A_SESSION_OVER_HTTPS,
    (SessionRule.ALWAYS, 'elsewhere'): ONLY_A_SESSION_OVER_HTTPS,
    (SessionRule.NON_LOOPBACK, 'loopback'): in_every_case(None),
    (SessionRule.NON_LOOPBACK, 'elsewhere'): ONLY_A_SESSION_OVER_HTTPS,
    (SessionRule.INVALID, 'loopback'): in_every_case(WRONG_VALUE),
    (SessionRule.INVALID, 'elsewhere'): in_every_case(WRONG_VALUE),
}


def answers(rule, files_protected, place):
    def answer(https, logged_in):
        refused = refusal(rule, files_protected, https, place == 'loopback', logged_in)
        return refused and (refused.status, refused.answer['error'])

    return Answers(http=answer(False, False), http_with_session=answer(False, True), https=answer(True, False), https_with_session=answer(True, True))


@pytest.mark.parametrize('place', ['loopback', 'elsewhere'])
@pytest.mark.parametrize('rule', SessionRule)
def test_which_request_is_refused_and_why(rule, place):
    assert answers(rule, True, place) == REFUSALS[rule, place]


@pytest.mark.parametrize('place', ['loopback', 'elsewhere'])
@pytest.mark.parametrize('rule', SessionRule)
def test_where_comfyui_serves_the_files_of_the_login_no_session_counts(rule, place):
    refused = REFUSALS[rule, place].http

    assert answers(rule, False, place) == in_every_case(refused and (WRONG_VALUE if rule is SessionRule.INVALID else NEEDS_NEWER_COMFYUI))


def test_scram_answers_the_exchange_of_rfc_7677():
    salt = 'W22ZaJ0SNY7soEsUEjb6gQ=='
    _, stored_key, server_key = scram_keys('pencil', salt, 4096)
    record = PasswordRecord('', 4096, base64.b64decode(salt), stored_key, server_key)
    nonce = 'rOprNGfwEbeRWgbNEkqO%hvYDpWUa2RaTCAfuxFIlj)hNlF$k0'
    message = f'n=user,r=rOprNGfwEbeRWgbNEkqO,r={nonce},s={salt},i=4096,c=biws,r={nonce}'.encode()

    signature = verify_proof(record, message, base64.b64decode('dHzbZapWIk4jUhN+Ute9ytag9zjfMHgsqmmiz7AndVQ='))

    assert b64(signature) == '6rriTRBi23WpRR/wtup+mMhUZUn/dB5nLTJRsjl95G4='
    assert verify_proof(record, message, bytes(32)) is None


def test_the_right_password_logs_in_and_a_wrong_one_does_not(login):
    set_password(login)

    log_in(login)
    sent, _ = answer_to(login.challenge(CLIENT_FIRST), 'open sesamf')
    assert refused(login.log_in, **sent) == {'error': 'invalid_password'}


def test_letters_that_come_as_other_bytes_are_the_same_password(login):
    composed, decomposed = 'caf\u00e9 \ud55c\uae00', 'cafe\u0301 \u1112\u1161\u11ab\u1100\u1173\u11af'
    assert composed != decomposed
    set_password(login, composed)

    log_in(login, decomposed)


def test_a_proof_works_once(login):
    set_password(login)
    sent = log_in(login)

    assert refused(login.log_in, **sent) == {'error': 'no_challenge'}


def test_a_challenge_ends_after_a_minute(login, clock):
    set_password(login)
    sent, _ = answer_to(login.challenge(CLIENT_FIRST), PASSWORD)
    clock.now += manager_login.CHALLENGE_SECONDS

    assert refused(login.log_in, **sent) == {'error': 'no_challenge'}


def test_only_so_many_challenges_wait(login, monkeypatch):
    monkeypatch.setattr(manager_login, 'PENDING_MAX', 3)
    set_password(login)
    first, _ = answer_to(login.challenge(CLIENT_FIRST), PASSWORD)
    for _ in range(3):
        login.challenge(CLIENT_FIRST)

    assert len(login.challenges.items) == 3
    assert refused(login.log_in, **first) == {'error': 'no_challenge'}


def test_without_a_password_there_is_nothing_to_log_in_to(login):
    assert refused(login.challenge, CLIENT_FIRST) == {'error': 'no_password'}


def test_what_is_kept_has_neither_the_password_nor_its_first_hash_nor_the_token(login, tmp_path):
    begun = login.begin_setup()
    login.finish_setup(**signed_setup(begun, TOKEN, PASSWORD))
    line = (tmp_path / manager_login.PASSWORD_FILE).read_text()

    scheme, hash_key, rounds, salt, stored_key, server_key = line.strip().split('$')
    assert (scheme, hash_key, rounds, salt) == ('scram-sha-256', begun['k'], str(ROUNDS), begun['s'])
    client_key, *keys = scram_keys(first_hash(hash_key, PASSWORD), salt, ROUNDS)
    assert [stored_key, server_key] == [b64(key) for key in keys]
    written = ''.join(path.read_text() for path in tmp_path.iterdir())
    assert not [secret for secret in (PASSWORD, TOKEN, first_hash(hash_key, PASSWORD), b64(client_key), client_key.hex()) if secret in written]


def test_the_number_of_rounds():
    assert manager_login.ROUNDS == 600_000


def test_the_hash_key_and_the_salt_are_new_at_every_setting(login):
    begun = [login.begin_setup() for _ in range(3)]

    assert len({one['k'] for one in begun}) == len({one['s'] for one in begun}) == 3


@pytest.mark.skipif(sys.platform == 'win32', reason='the files of Windows have no mode')
def test_only_the_owner_can_read_what_is_kept(login, tmp_path):
    set_password(login)

    assert stat.S_IMODE((tmp_path / manager_login.PASSWORD_FILE).stat().st_mode) == 0o600


def test_a_password_that_is_set_empties_the_token_and_makes_its_line_a_comment_again(login, config):
    set_password(login)

    assert config.text() == '[default]\n# mine\nlogin_session = always\n# login_reset_token =\nuse_uv = True\n'
    assert refused(login.begin_setup) == {'error': 'no_reset_token'}


def test_a_token_counts_from_the_moment_it_is_in_the_file(login, config):
    set_password(login)
    config.write(config.text().replace('# login_reset_token =', 'login_reset_token = another-token'))
    set_password(login, 'another password', 'another-token')

    log_in(login, 'another password')
    sent, _ = answer_to(login.challenge(CLIENT_FIRST), PASSWORD)
    assert refused(login.log_in, **sent) == {'error': 'invalid_password'}


@pytest.mark.parametrize('line', ['', '# login_reset_token = a-token-of-mine', 'login_reset_token =', 'login_reset_token = short-7',
                                  'login_reset_token = t\u00f6ken-of-mine'], ids=['no line', 'comment', 'empty', 'short', 'not ASCII'])
def test_without_a_token_that_can_be_used_no_password_is_set(login, config, line, tmp_path):
    begun = login.begin_setup()
    config.write(f'[default]\nlogin_session = always\n{line}\n')

    assert refused(login.finish_setup, **signed_setup(begun, TOKEN, PASSWORD)) == {'error': 'no_reset_token'}
    assert refused(login.begin_setup) == {'error': 'no_reset_token'}
    assert not (tmp_path / manager_login.PASSWORD_FILE).exists()


def test_a_wrong_token_sets_nothing_and_stays_in_the_file(login, config):
    before = config.text()

    assert refused(set_password, login, token='some-other-token') == {'error': 'wrong_reset_token'}
    assert config.text() == before
    assert login.record() is None


@pytest.mark.parametrize('changed', ['stored_key', 'server_key'])
def test_the_signature_is_of_the_values_that_are_set(login, changed):
    setup = signed_setup(login.begin_setup(), TOKEN, PASSWORD)
    setup[changed] = b64(bytes(32))

    assert refused(login.finish_setup, **setup) == {'error': 'wrong_reset_token'}
    assert login.record() is None


def test_a_setup_works_once_and_ends(login, clock):
    setup = signed_setup(login.begin_setup(), 'some-other-token', PASSWORD)
    refused(login.finish_setup, **setup)
    late = signed_setup(login.begin_setup(), TOKEN, PASSWORD)
    clock.now += manager_login.SETUP_SECONDS

    assert refused(login.finish_setup, **setup) == {'error': 'no_setup'}
    assert refused(login.finish_setup, **late) == {'error': 'no_setup'}


@pytest.mark.skipif(sys.platform == 'win32' or os.geteuid() == 0, reason='needs a file that this user cannot write')
def test_a_config_ini_that_cannot_be_written_sets_nothing_and_keeps_the_token(login, config):
    before = config.text()
    config.path.chmod(0o444)

    assert refused(set_password, login) == {'error': 'config_not_writable'}
    assert config.text() == before
    assert login.record() is None


@pytest.mark.skipif(sys.platform == 'win32' or os.geteuid() == 0, reason='needs a folder that this user cannot write')
def test_a_folder_that_cannot_be_written_sets_nothing_and_keeps_the_token(login, config, tmp_path):
    before = config.text()
    tmp_path.chmod(0o555)
    try:
        assert refused(set_password, login) == {'error': 'login_files_not_writable'}
    finally:
        tmp_path.chmod(0o755)

    assert config.text() == before
    assert os.listdir(tmp_path) == ['config.ini']
    set_password(login)
    log_in(login)


def test_a_record_that_cannot_be_read_is_no_password(login, tmp_path):
    (tmp_path / manager_login.PASSWORD_FILE).write_text('scram-sha-256$not a record')

    assert login.record() is None


def test_a_session_ends_after_seven_days(login, clock):
    token = login.sessions.issue()

    clock.now += 7 * 24 * 60 * 60 - 1
    assert login.sessions.is_valid(token)
    clock.now += 1
    assert not login.sessions.is_valid(token)


def test_a_session_ends_with_the_server_that_made_it(login, start):
    set_password(login)
    token = login.sessions.issue()
    after_a_restart = start()

    assert login.sessions.is_valid(token)
    assert not after_a_restart.sessions.is_valid(token)
    log_in(after_a_restart)


def test_the_password_is_the_only_thing_that_the_login_keeps(login, tmp_path):
    set_password(login)
    login.sessions.issue()
    login.sessions.end_all()

    assert sorted(os.listdir(tmp_path)) == ['config.ini', 'login.password']


def test_a_new_password_and_the_end_of_all_sessions_end_every_session(login):
    def valid(*tokens):
        return [login.sessions.is_valid(token) for token in tokens]

    before = login.sessions.issue()
    set_password(login)
    first = login.sessions.issue()
    assert valid(before, first) == [False, True]
    login.sessions.end_all()
    second = login.sessions.issue()
    assert valid(before, first, second) == [False, False, True]


def test_a_session_that_the_login_did_not_give_is_none(login):
    token = login.sessions.issue()

    assert login.sessions.is_valid(token)
    for made_up in (token[:-1], token + 'a', token[::-1], 'x', '', None):
        assert not login.sessions.is_valid(made_up), made_up


def test_from_the_third_wrong_try_on_the_next_one_waits_longer_every_time(login, clock):
    set_password(login)
    answers = []
    for _ in range(12):
        sent, _ = answer_to(login.challenge(CLIENT_FIRST), 'wrong')
        answers.append(refused(login.log_in, **sent))
        clock.now += answers[-1].get('retry_after', 0)

    assert {answer['error'] for answer in answers} == {'invalid_password'}
    assert [answer.get('retry_after', 0) for answer in answers] == [0, 0, 1, 2, 4, 8, 16, 32, 64, 128, 256, 300]


def test_while_it_waits_even_the_right_password_is_refused(login, clock):
    set_password(login)
    right, _ = answer_to(login.challenge(CLIENT_FIRST), PASSWORD)
    for _ in range(3):
        sent, _ = answer_to(login.challenge(CLIENT_FIRST), 'wrong')
        refused(login.log_in, **sent)

    assert refused(login.log_in, **right) == {'error': 'too_many_attempts', 'retry_after': 1}
    assert refused(login.challenge, CLIENT_FIRST) == {'error': 'too_many_attempts', 'retry_after': 1}
    clock.now += 1
    log_in(login)


def test_wrong_tokens_and_wrong_passwords_count_together_and_a_right_one_starts_anew(login, config, clock):
    set_password(login)
    config.write(config.text().replace('# login_reset_token =', f'login_reset_token = {TOKEN}'))
    for _ in range(2):
        refused(set_password, login, token='some-other-token')
    sent, _ = answer_to(login.challenge(CLIENT_FIRST), 'wrong')

    assert refused(login.log_in, **sent) == {'error': 'invalid_password', 'retry_after': 1}
    assert refused(login.begin_setup) == {'error': 'too_many_attempts', 'retry_after': 1}
    clock.now += 1
    log_in(login)
    sent, _ = answer_to(login.challenge(CLIENT_FIRST), 'wrong')
    assert refused(login.log_in, **sent) == {'error': 'invalid_password'}
