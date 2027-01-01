import asyncio
import re
import threading
import time
import uuid

import jwt
from aiohttp import web
from cryptography.hazmat.primitives.asymmetric import ec

NONCE = re.compile(r'[A-Za-z0-9_-]{32,128}')
KID = 'a-key-of-comfy-cloud'
SECONDS_AHEAD_OF_THE_MANAGER = 5
TOKEN_ROUTE, JWKS_ROUTE = '/api/auth/instance-token', '/.well-known/jwks.json'


class ComfyCloudStandIn:
    def __init__(self, issuer=None, host='127.0.0.1', port=0, tls=None):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.verified = {'alice@example.com': True, 'bob@example.com': True, 'mallory@example.com': True}
        self.jwks_instead = None
        self.refusal = None
        self.seen = []

        @web.middleware
        async def note(request, handler):
            self.seen.append((request.method, request.path))
            return await handler(request)

        app = web.Application(middlewares=[note])
        app.add_routes([web.get(JWKS_ROUTE, self.jwks), web.options(TOKEN_ROUTE, self.preflight), web.post(TOKEN_ROUTE, self.instance_token)])
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.runner = web.AppRunner(app)

        async def serve():
            await self.runner.setup()
            await web.TCPSite(self.runner, host, port, ssl_context=tls).start()

        asyncio.run_coroutine_threadsafe(serve(), self.loop).result()
        self.issuer = issuer or f'http{"s" if tls else ""}://{host}:{self.runner.addresses[0][1]}'

    def stop(self):
        if self.loop.is_running():
            asyncio.run_coroutine_threadsafe(self.runner.cleanup(), self.loop).result()
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join()

    def token(self, for_nonce, account='alice@example.com', signed_by=None, algorithm='ES256', kid=KID, **changed_claims):
        now = int(time.time()) + SECONDS_AHEAD_OF_THE_MANAGER
        claims = {'iss': self.issuer, 'sub': 'a-user', 'aud': ['comfy-instance'], 'exp': now + 120, 'iat': now, 'jti': str(uuid.uuid4()),
                  'email': account, 'email_verified': self.verified.get(account, True), 'nonce': for_nonce, **changed_claims}
        claims = {name: value for name, value in claims.items() if value is not None}
        return jwt.encode(claims, signed_by or self.key, algorithm=algorithm, headers={'kid': kid})

    async def preflight(self, _):
        return web.Response(status=204, headers={'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'Authorization, *', 'Access-Control-Allow-Methods': 'POST'})

    async def instance_token(self, request):
        headers = {'Access-Control-Allow-Origin': '*', 'Cache-Control': 'no-store'}
        if self.refusal:
            status, body = self.refusal
            return web.json_response(body, status=status, headers=headers)
        nonce = (await request.json())['nonce']
        if not NONCE.fullmatch(nonce):
            return web.json_response({'code': 'invalid_nonce', 'message': ''}, status=400, headers=headers)
        account = request.headers['Authorization'].removeprefix('Bearer ')
        return web.json_response({'token': self.token(nonce, account)}, headers=headers)

    async def jwks(self, _):
        if self.jwks_instead:
            return web.Response(**self.jwks_instead)
        public = jwt.algorithms.ECAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        return web.json_response({'keys': [{**public, 'kid': KID, 'alg': f'ES{self.key.key_size}', 'use': 'sig'}]})
