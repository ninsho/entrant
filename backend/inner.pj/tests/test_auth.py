"""専用の一時DB・Redisキーを使う統合テスト。MongoDB・Redisの起動が必要。"""

from datetime import UTC, datetime
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import jwt
from pymongo.errors import AutoReconnect
from redis.exceptions import ConnectionError as RedisConnectionError

from app.config import COOKIE_NAME, Settings
from app.main import create_app
from app.security import passwords


class AuthenticationTests(unittest.TestCase):
    """認証APIの振る舞いを、実際のMongoDB・Redisに対して確かめる。"""

    @classmethod
    def setUpClass(cls):
        """テスト専用のDB名と失効キーでアプリを起動する。"""
        suffix = uuid4().hex
        cls.settings = Settings(
            jwt_secret="test-secret-" + "a" * 64,
            auth_mode="password",
            mongo_database=f"inner_test_{suffix}", revocation_key=f"test:{suffix}:revoked_tokens",
            allowed_origins=["http://testserver"],
        )
        cls.application = create_app(cls.settings)
        cls.client = TestClient(cls.application, headers={"Origin": "http://testserver"})
        cls.client.__enter__()
        cls.store = cls.application.state.resources

    @classmethod
    def tearDownClass(cls):
        """テストで作ったデータベースと失効キーを削除し、クライアントを閉じる。"""
        try:
            cls.store.mongo.drop_database(cls.settings.mongo_database)
            cls.store.redis.delete(cls.settings.revocation_key)
        finally:
            cls.client.__exit__(None, None, None)

    def setUp(self):
        """各テストの前にCookieを捨て、重複しない資格情報を用意する。"""
        self.client.cookies.clear()
        self.credentials = {"login": f"user-{uuid4().hex}", "password": "example-password-123"}

    def register(self):
        """用意した資格情報で登録し、作成されたユーザーを返す。"""
        response = self.client.post("/api/auth/register", json=self.credentials)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def login(self):
        """用意した資格情報でログインし、応答を返す。"""
        response = self.client.post("/api/auth/login", json=self.credentials)
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def use_token(self, token):
        """以降のリクエストで使うトークンを差し替える。"""
        self.client.cookies.clear()
        self.client.cookies.set(COOKIE_NAME, token, domain="testserver.local", path="/api")

    def claims(self, token):
        """トークンを検証付きで復号し、クレームを取り出す。"""
        return jwt.decode(token, self.settings.jwt_secret.get_secret_value(), algorithms=["HS256"],
                          audience=self.settings.jwt_audience, issuer=self.settings.jwt_issuer)

    def test_registration_login_restore_and_cookie(self):
        """登録からログインまでの一連と、Cookie属性・クレーム・保存内容を確かめる。"""
        self.assertEqual(self.client.get("/api/auth/config").json(), {"mode": "password"})
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        user = self.register()
        self.assertNotIn(COOKIE_NAME, self.client.cookies)
        response = self.login()
        cookie = response.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=lax", cookie)
        self.assertIn("path=/api", cookie)
        self.assertEqual(response.headers["cache-control"], "no-store")
        token = self.client.cookies[COOKIE_NAME]
        claims = self.claims(token)
        self.assertEqual(claims["exp"] - claims["iat"], 3600)
        self.assertIsNone(self.store.redis.zscore(self.settings.revocation_key, claims["sid"]))
        self.assertEqual(self.client.get("/api/auth/me").json()["id"], user["id"])
        self.assertNotIn(token, response.text)
        stored = self.store.db.users.find_one({"_id": user["id"]})
        self.assertTrue(passwords.verify(stored["password_hash"], self.credentials["password"]))
        self.assertNotIn("password", stored)
        self.assertNotIn("password_hash", response.json())

    def test_sso_mode_disables_password_routes(self):
        """SSOモードでは登録とログインのAPIが現れない。"""
        sso_app = create_app(self.settings.model_copy(update={"auth_mode": "sso"}))
        with TestClient(sso_app, headers={"Origin": "http://testserver"}) as client:
            self.assertEqual(client.get("/api/auth/config").json(), {"mode": "sso"})
            self.assertEqual(client.post("/api/auth/register", json=self.credentials).status_code, 404)
            self.assertEqual(client.post("/api/auth/login", json=self.credentials).status_code, 404)

    def test_duplicate_and_trimmed_case_sensitive_login(self):
        """ログイン名は前後の空白を除いて重複判定し、大文字小文字は別名として扱う。"""
        self.credentials["login"] = "  " + self.credentials["login"] + "  "
        user = self.register()
        self.assertEqual(user["login"], self.credentials["login"].strip())
        self.assertEqual(self.client.post("/api/auth/register", json=self.credentials).status_code, 409)
        self.login()
        self.credentials["login"] = user["login"].upper()
        self.assertEqual(self.client.post("/api/auth/register", json=self.credentials).status_code, 201)

    def test_password_is_not_trimmed(self):
        """パスワードの前後の空白は意味を持ち、取り除かれない。"""
        self.credentials["password"] = "  example-password  "
        self.register()
        self.login()
        self.credentials["password"] = self.credentials["password"].strip()
        self.assertEqual(self.client.post("/api/auth/login", json=self.credentials).status_code, 401)

    def test_failed_login_does_not_reveal_user_existence_and_records_failure(self):
        """既知・未知どちらのログイン名でも同じ401を返し、失敗は履歴に残す。"""
        user = self.register()
        body = {**self.credentials, "password": "wrong-password"}
        known = self.client.post("/api/auth/login", json=body)
        unknown = self.client.post("/api/auth/login", json={**body, "login": "absent-" + uuid4().hex})
        self.assertEqual(known.status_code, 401)
        self.assertEqual(unknown.status_code, 401)
        self.assertEqual(known.json(), unknown.json())
        self.assertNotIn(COOKIE_NAME, self.client.cookies)
        self.assertEqual(self.store.db.auth_events.count_documents({"user_id": user["id"], "event": "login_failure"}), 1)

    def test_invalid_inputs_do_not_echo_password(self):
        """検証エラーの応答にパスワードや入力値を含めない。"""
        for body in ({**self.credentials, "password": "secret"}, {**self.credentials, "login": " "},
                     {**self.credentials, "password": "p" * 129}):
            with self.subTest(body_field_lengths={key: len(value) for key, value in body.items()}):
                response = self.client.post("/api/auth/register", json=body)
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(body["password"], response.text)
                self.assertNotIn('"input"', response.text)

    def test_token_validation(self):
        """クレームの改変や鍵・署名方式の違いを、いずれも401として拒む。"""
        self.register()
        self.login()
        claims = self.claims(self.client.cookies[COOKIE_NAME])
        variants = [
            {**claims, "exp": int(datetime.now(UTC).timestamp()) - 1},
            {**claims, "iat": claims["exp"] + 100},
            {**claims, "aud": "another-api"}, {**claims, "iss": "another-issuer"},
            {**claims, "sid": "not-a-uuid"}, {**claims, "sub": str(uuid4())},
            {key: value for key, value in claims.items() if key != "sid"},
        ]
        for changed in variants:
            with self.subTest(changed_claims=set(changed)):
                self.use_token(jwt.encode(changed, self.settings.jwt_secret.get_secret_value(), algorithm="HS256"))
                self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        for algorithm, key in (("HS256", "wrong-key-" + "x" * 64),
                               ("HS384", self.settings.jwt_secret.get_secret_value())):
            self.use_token(jwt.encode(claims, key, algorithm=algorithm))
            self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

    def test_logout_revokes_only_current_token_and_cleans_expired_records(self):
        """ログアウトは使用中のトークンだけを失効させ、期限切れの失効記録を掃除する。"""
        self.register()
        self.login()
        first = self.client.cookies[COOKIE_NAME]
        self.login()
        second = self.client.cookies[COOKIE_NAME]
        self.assertNotEqual(first, second)
        now = int(datetime.now(UTC).timestamp())
        self.store.redis.zadd(self.settings.revocation_key, {"expired": now - 5, "unexpired": now + 3600})
        response = self.client.post("/api/auth/logout")
        self.assertEqual(response.status_code, 204)
        self.assertNotIn(COOKIE_NAME, self.client.cookies)
        self.assertIsNone(self.store.redis.zscore(self.settings.revocation_key, "expired"))
        self.assertIsNotNone(self.store.redis.zscore(self.settings.revocation_key, "unexpired"))
        self.use_token(second)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.client.get("/api/auth/history").status_code, 401)
        self.use_token(first)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)

    def test_history_is_private_and_paginated(self):
        """履歴は本人の分だけを返し、limit・offsetで区切る。範囲外の指定は422。"""
        first_user = self.register()
        self.login()
        self.client.post("/api/auth/logout")
        self.login()
        one = self.client.get("/api/auth/history?limit=1").json()
        two = self.client.get("/api/auth/history?limit=1&offset=1").json()
        self.assertTrue(one["has_more"])
        self.assertNotEqual(one["items"][0]["id"], two["items"][0]["id"])
        history = self.client.get("/api/auth/history").json()["items"]
        self.assertEqual(len(history), 3)
        self.assertIn("logout", [item["event"] for item in history])
        self.assertEqual(self.client.get("/api/auth/history?limit=101").status_code, 422)
        self.assertEqual(self.client.get("/api/auth/history?offset=-1").status_code, 422)
        self.credentials["login"] = "other-" + uuid4().hex
        self.register()
        self.login()
        other = self.client.get(f'/api/auth/history?user_id={first_user["id"]}').json()["items"]
        self.assertEqual(len(other), 1)
        self.assertNotIn(other[0]["id"], [item["id"] for item in history])
        self.assertEqual(set(other[0]), {"id", "event", "occurred_at"})

    def test_origin_protection(self):
        """許可外のOriginやOrigin欠落の更新系リクエストを403で拒む。"""
        for origin in ("https://other.example", "null", ""):
            response = self.client.post("/api/auth/register", json=self.credentials, headers={"Origin": origin})
            self.assertEqual(response.status_code, 403)
        request = self.client.build_request("POST", "/api/auth/register", json=self.credentials)
        request.headers.pop("origin")
        self.assertEqual(self.client.send(request).status_code, 403)

    def test_redis_failure_never_allows_authentication_or_logout(self):
        """Redis障害時は認証もログアウトも通さず503を返し、Cookieも発行しない。"""
        self.register()
        self.login()
        with patch.object(self.store.redis, "zscore", side_effect=RedisConnectionError("offline")):
            self.assertEqual(self.client.get("/api/auth/me").status_code, 503)
            self.assertEqual(self.client.post("/api/auth/logout").status_code, 503)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)
        self.client.cookies.clear()
        with patch.object(self.store.redis, "ping", side_effect=RedisConnectionError("offline")):
            self.assertEqual(self.client.post("/api/auth/login", json=self.credentials).status_code, 503)
            self.assertNotIn(COOKIE_NAME, self.client.cookies)

    def test_mongo_failure_returns_service_unavailable(self):
        """MongoDB障害時のログインは503を返す。"""
        with patch("pymongo.collection.Collection.find_one", side_effect=AutoReconnect("offline")):
            self.assertEqual(self.client.post("/api/auth/login", json=self.credentials).status_code, 503)


if __name__ == "__main__":
    unittest.main()
