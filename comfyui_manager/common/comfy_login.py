import asyncio
import logging
import secrets
import ssl

import jwt

from .manager_login import Pending, Refused

ISSUER = 'https://cloud.comfy.org'
AUDIENCE = 'comfy-instance'
NONCE_SECONDS = 60
REQUIRED_CLAIMS = ['email', 'nonce']
THE_NONCE_BOUNDS_THE_AGE_OF_A_TOKEN = {'verify_exp': False, 'verify_iat': False}


def _failed(status, error, why):
    logging.warning(f'[ComfyUI-Manager] A login with a Comfy account failed ({error}): {why}')
    return Refused(status, error)


class ComfyLogin:
    def __init__(self, accounts, offline):
        self.accounts = accounts
        self.offline = offline
        self.nonces = Pending(NONCE_SECONDS)
        self.cloud_keys = jwt.PyJWKClient(f'{ISSUER}/.well-known/jwks.json', timeout=10, ssl_context=ssl.create_default_context())

    def begin(self):
        if not self.accounts:
            raise Refused(403, 'no_allowed_account')
        if self.offline:
            raise Refused(403, 'network_mode_offline')
        nonce = secrets.token_urlsafe(32)
        self.nonces.add(nonce, True)
        return nonce

    def _verified_claims(self, token):
        try:
            key = self.cloud_keys.get_signing_key_from_jwt(token)
        except (jwt.PyJWKClientConnectionError, OSError, ValueError) as e:
            raise _failed(502, 'comfy_cloud_unreachable', f'{type(e).__name__}: {e}')
        except jwt.PyJWTError as e:
            raise _failed(403, 'token_invalid', type(e).__name__)
        try:
            return jwt.decode(token, key, algorithms=['ES256'], issuer=ISSUER, audience=AUDIENCE,
                              options={'require': REQUIRED_CLAIMS, **THE_NONCE_BOUNDS_THE_AGE_OF_A_TOKEN})
        except jwt.PyJWTError as e:
            raise _failed(403, 'token_invalid', type(e).__name__)

    async def finish(self, token):
        claims = await asyncio.to_thread(self._verified_claims, token)
        if not self.nonces.take(claims['nonce']):
            raise Refused(409, 'no_nonce')
        account = claims['email'].lower()
        if account not in self.accounts:
            raise Refused(403, 'account_not_allowed', account=claims['email'])
        return account
