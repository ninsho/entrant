"""outer.pj の Entra 署名検証を、模擬 JWKS と署名済み JWT で確かめる。"""

from datetime import UTC, datetime, timedelta
import unittest
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
import httpx
import jwt

from app.entra import EntraVerifier


class EntraVerifierTests(unittest.IsolatedAsyncioTestCase):
    """有効な API トークンだけを受け入れる。"""

    async def asyncSetUp(self):
        """テスト用の鍵とテナント固有の OpenID 応答を用意する。"""
        self.tenant = str(uuid4())
        self.api = str(uuid4())
        self.spa = str(uuid4())
        self.oid = str(uuid4())
        self.issuer = f"https://login.microsoftonline.com/{self.tenant}/v2.0"
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = jwt.algorithms.RSAAlgorithm.to_jwk(self.private_key.public_key(), as_dict=True)
        self.jwk = {**public, "kid": "test-key", "alg": "RS256", "use": "sig", "issuer": self.issuer}
        self.requests = []
        self.jwks_status = 200

        def respond(request: httpx.Request) -> httpx.Response:
            """公開設定と JWKS だけを返す。JWKS は障害も再現できるようにしてある。"""
            self.requests.append(str(request.url))
            if request.url.path.endswith("/.well-known/openid-configuration"):
                return httpx.Response(200, json={
                    "issuer": self.issuer,
                    "jwks_uri": f"https://login.microsoftonline.com/{self.tenant}/discovery/v2.0/keys",
                })
            if self.jwks_status != 200:
                return httpx.Response(self.jwks_status)
            return httpx.Response(200, json={"keys": [self.jwk]})

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        self.verifier = EntraVerifier(self.tenant, self.api, self.spa, "access_as_user", self.client)

    async def asyncTearDown(self):
        """テスト用クライアントを閉じる。"""
        await self.client.aclose()

    def token(self, **overrides):
        """指定したクレームだけを変えた RS256 トークンを作る。"""
        now = datetime.now(UTC)
        claims = {
            "aud": self.api, "iss": self.issuer, "tid": self.tenant,
            "oid": self.oid, "ver": "2.0", "azp": self.spa,
            "scp": "access_as_user", "preferred_username": "alice@example.com",
            "iat": now, "nbf": now, "exp": now + timedelta(minutes=10),
        }
        claims.update(overrides)
        return jwt.encode(claims, self.private_key, algorithm="RS256", headers={"kid": "test-key"})

    async def test_accepts_signed_api_token_and_caches_keys(self):
        """署名・権限が正しければ利用者 ID を返し、公開鍵を再利用する。"""
        for _ in range(2):
            identity = await self.verifier.verify(self.token())
            self.assertEqual((identity.oid, identity.tenant_id, identity.login),
                             (self.oid, self.tenant, "alice@example.com"))
        self.assertEqual(len(self.requests), 2)

    async def test_rejects_wrong_audience_issuer_tenant_and_expiry(self):
        """別 API・別発行元・別テナント・期限切れのトークンは 401。"""
        variants = (
            {"aud": str(uuid4())}, {"iss": "https://example.com"},
            {"tid": str(uuid4())}, {"exp": datetime.now(UTC) - timedelta(seconds=1)},
            {"ver": "1.0"}, {"scp": 42},
        )
        for changed in variants:
            with self.subTest(changed=changed):
                with self.assertRaises(HTTPException) as raised:
                    await self.verifier.verify(self.token(**changed))
                self.assertEqual(raised.exception.status_code, 401)

    async def test_rejects_wrong_client_or_scope(self):
        """別の画面アプリと権限不足は 403。"""
        for changed in ({"azp": str(uuid4())}, {"scp": "User.Read"}):
            with self.subTest(changed=changed):
                with self.assertRaises(HTTPException) as raised:
                    await self.verifier.verify(self.token(**changed))
                self.assertEqual(raised.exception.status_code, 403)

    async def test_unknown_key_identifier_does_not_refetch_every_time(self):
        """偽の kid を連打されても、JWKS の取り直しは下限間隔より細かくならない。"""
        await self.verifier.verify(self.token())
        self.assertEqual(len(self.requests), 2)
        forged = jwt.encode({"aud": self.api}, self.private_key, algorithm="RS256",
                            headers={"kid": "unknown-key"})
        for _ in range(5):
            with self.assertRaises(HTTPException) as raised:
                await self.verifier.verify(forged)
            self.assertEqual(raised.exception.status_code, 401)
        self.assertEqual(len(self.requests), 2)
        # 下限間隔を過ぎれば、鍵の入れ替えに追従するため取り直す。
        self.verifier.keys_retry_after = 0
        with self.assertRaises(HTTPException):
            await self.verifier.verify(forged)
        self.assertEqual(len(self.requests), 4)

    async def test_unavailable_jwks_is_reported_as_an_outage(self):
        """公開鍵を取得できないのはこちら側の障害なので、401ではなく503とする。"""
        self.jwks_status = 500
        for _ in range(2):
            # 2回目は下限間隔の内側で取り直さないが、鍵が無い以上やはり503。
            with self.assertRaises(HTTPException) as raised:
                await self.verifier.verify(self.token())
            self.assertEqual(raised.exception.status_code, 503)

    async def test_rejects_wrong_signature_and_key_issuer(self):
        """署名が違う鍵と別テナント向け公開鍵は拒否する。"""
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        token = jwt.encode({"aud": self.api}, other_key, algorithm="RS256", headers={"kid": "test-key"})
        with self.assertRaises(HTTPException) as raised:
            await self.verifier.verify(token)
        self.assertEqual(raised.exception.status_code, 401)
        self.jwk["issuer"] = "https://login.microsoftonline.com/other/v2.0"
        # 期限と、偽のkid対策で入れた取り直しの下限時刻の両方を戻して取得させる。
        self.verifier.keys_expires_at = 0
        self.verifier.keys_retry_after = 0
        with self.assertRaises(HTTPException) as raised:
            await self.verifier.verify(self.token())
        self.assertEqual(raised.exception.status_code, 401)
