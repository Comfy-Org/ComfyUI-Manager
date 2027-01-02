import json
import os
import re
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, run_node
from login_testutil import first_hash

pytestmark = pytest.mark.skipif(NODE is None, reason='node is required to execute the login client')

JS = JsSource(Path(os.environ.get('MANAGER_JS_DIR') or (Path(__file__).resolve().parent.parent / 'js')))


def run(script):
    return run_node("import crypto from 'node:crypto'; globalThis.crypto ??= crypto.webcrypto;\n"
                    + re.sub(r'^export ', '', JS.text('login-client.js'), flags=re.MULTILINE) + script)


def test_the_proof_is_the_one_of_rfc_7677():
    found = run("""
        const nonce = 'rOprNGfwEbeRWgbNEkqO%hvYDpWUa2RaTCAfuxFIlj)hNlF$k0';
        const keys = await scramKeys('pencil', 'W22ZaJ0SNY7soEsUEjb6gQ==', 4096);
        const message = `n=user,r=rOprNGfwEbeRWgbNEkqO,r=${nonce},s=W22ZaJ0SNY7soEsUEjb6gQ==,i=4096,c=biws,r=${nonce}`;
        console.log(JSON.stringify(await scramProof(keys, message)));
    """)

    assert found == {'proof': 'dHzbZapWIk4jUhN+Ute9ytag9zjfMHgsqmmiz7AndVQ=', 'serverFinal': 'v=6rriTRBi23WpRR/wtup+mMhUZUn/dB5nLTJRsjl95G4='}


@pytest.mark.parametrize('typed', ['open sesame', 'cafe\u0301', '\u1112\u1161\u11ab', '\ufb01', ''], ids=['letters', 'accent', 'Hangul', 'ligature', 'empty'])
def test_the_first_hash_is_of_the_normalized_text(typed):
    key = '8b1a0c56-1f0e-4a57-9a3b-0d5f6c7e8f90'

    assert run('console.log(JSON.stringify(await firstHash(%s, %s)));' % (json.dumps(key), json.dumps(typed))) == first_hash(key, typed)


def test_no_request_has_what_was_typed():
    sent = run("""
        const sent = [];
        const answers = {
            'setup/begin': {k: '8b1a0c56-1f0e-4a57-9a3b-0d5f6c7e8f90', s: 'W22ZaJ0SNY7soEsUEjb6gQ==', i: 1000},
            challenge: {server_first: 'r=abc,s=W22ZaJ0SNY7soEsUEjb6gQ==,i=1000,k=8b1a0c56-1f0e-4a57-9a3b-0d5f6c7e8f90'}
        };
        const client = new LoginClient(async (path, options) => {
            sent.push([path, options.headers['Content-Type'], Object.keys(JSON.parse(options.body)), options.body]);
            return {ok: true, status: 200, json: async () => answers[path] ?? {}};
        });
        await client.setPassword('a-token-of-mine', 'open sesame');
        await client.logIn('open sesame');
        console.log(JSON.stringify(sent));
    """)

    assert [entry[:3] for entry in sent] == [
        ['setup/begin', 'application/json', []], ['setup/finish', 'application/json', ['hash_key', 'stored_key', 'server_key', 'signature']],
        ['challenge', 'application/json', ['client_first_bare']], ['login', 'application/json', ['client_final_no_proof', 'proof']]]
    secrets = ('open sesame', 'a-token-of-mine', first_hash('8b1a0c56-1f0e-4a57-9a3b-0d5f6c7e8f90', 'open sesame'))
    assert not [secret for secret in secrets for entry in sent if secret in entry[3]]


def test_a_server_that_does_not_have_the_record_is_not_believed():
    answer = run("""
        const client = new LoginClient(async (path) => ({ok: true, status: 200, json: async () => path == 'challenge'
            ? {server_first: 'r=abc,s=W22ZaJ0SNY7soEsUEjb6gQ==,i=1000,k=8b1a0c56-1f0e-4a57-9a3b-0d5f6c7e8f90'} : {server_final: 'v=AAAA'}}));
        console.log(JSON.stringify(await client.logIn('open sesame')));
    """)

    assert answer == {'error': 'unknown_server'}
