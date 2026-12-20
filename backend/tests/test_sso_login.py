"""outer.pj のSSOログイン口が、発行・対応付け・記録・失敗の切り分けを満たすことを確かめる。"""

import json
import os
import unittest
from unittest import mock
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
import httpx
import psycopg
from psycopg.rows import dict_row

from app.entra import EntraIdentity
from app.main import create_app


class StubVerifier:
    """Entraの検証結果を固定で返す代役。署名検証そのものはtest_entra.pyで確かめている。"""

    def __init__(self, identity: EntraIdentity):
        """検証に通ったことにする利用者を固定する。"""
        self.identity = identity

    async def verify(self, token: str) -> EntraIdentity:
        """決めたトークンだけを通し、それ以外は本物と同じく401とする。"""
        if token != "valid-token":
            raise HTTPException(401, "認証情報が無効、または期限切れです。")
        return self.identity


class SsoLoginTests(unittest.TestCase):
    """SSOモードのouter.pjを、inner.pjの代役と実PostgreSQLで確かめる。PostgreSQLの起動が必要。"""

    @classmethod
    def setUpClass(cls):
        """SSOモードの環境変数を敷き、発行口だけを再現するinner.pjの代役を差し込む。"""
        cls.tenant = str(uuid4())
        cls.secret = "test-issuer-secret"
        cls.environment = mock.patch.dict(os.environ, {
            "AUTH_MODE": "sso",
            "SSO_ISSUER_SECRET": cls.secret,
            "SSO_SESSION_LIFETIME_SECONDS": "900",
            "ENTRA_TENANT_ID": cls.tenant,
            "ENTRA_API_CLIENT_ID": str(uuid4()),
            "ENTRA_SPA_CLIENT_ID": str(uuid4()),
        })
        cls.environment.start()
        cls.state = {"status": 200, "user_id": None, "offline": False, "requests": []}

        def inner(request: httpx.Request) -> httpx.Response:
            """発行口だけを再現する。状態を差し替えて失敗応答も返せるようにしてある。"""
            if cls.state["offline"]:
                raise httpx.ConnectError("offline", request=request)
            cls.state["requests"].append(request)
            if cls.state["status"] != 200:
                return httpx.Response(cls.state["status"], json={"detail": "発行できません。"})
            return httpx.Response(
                200,
                json={
                    "id": cls.state["user_id"], "login": "alice@example.com",
                    "tenant_id": cls.tenant, "expires_at": "2026-12-31T00:00:00Z",
                },
                headers={"set-cookie": "inner_session=issued; HttpOnly; Path=/api; SameSite=lax"},
            )

        cls.client_for_inner = httpx.AsyncClient(
            transport=httpx.MockTransport(inner), base_url="http://inner-pj:8000",
        )
        cls.application = create_app(cls.client_for_inner)
        cls.client = TestClient(cls.application, headers={"Origin": "http://localhost:4200"})
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        """テストで作った行を消し、クライアントと環境変数を元へ戻す。"""
        try:
            with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
                for table in ("sso_events", "app_users"):
                    connection.execute(f"DELETE FROM {table} WHERE tenant_id = %s", (cls.tenant,))
        finally:
            cls.client.__exit__(None, None, None)
            cls.environment.stop()

    def setUp(self):
        """各テストに固有のEntra利用者を割り当て、発行が成功する状態へ戻す。"""
        self.oid = str(uuid4())
        self.user_id = str(uuid4())
        self.application.state.entra_verifier = StubVerifier(
            EntraIdentity(self.oid, self.tenant, "alice@example.com"),
        )
        self.state["status"] = 200
        self.state["user_id"] = self.user_id
        self.state["offline"] = False
        self.state["requests"].clear()
        self.client.cookies.clear()

    def sign_in(self, token="valid-token", headers=None):
        """SSOログインを1回行い、応答を返す。headersに空の辞書を渡すと無指定になる。"""
        if headers is None:
            headers = {"authorization": f"Bearer {token}"}
        return self.client.post("/api/auth/sso", headers=headers)

    def rows(self, table, column="entra_oid"):
        """テスト対象のEntra利用者について、指定した表の行を読む。"""
        with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as connection:
            found = connection.execute(f"SELECT * FROM {table} WHERE {column} = %s", (self.oid,))
            return found.fetchall()

    def test_endpoints_are_absent_outside_sso_mode(self):
        """パスワード認証のときはSSOの口を生やさない。"""
        with mock.patch.dict(os.environ, {"AUTH_MODE": "password"}):
            self.assertEqual(self.client.get("/api/auth/sso/config").status_code, 404)
            self.assertEqual(self.sign_in().status_code, 404)
        self.assertEqual(self.state["requests"], [])

    def test_bearer_token_is_required(self):
        """Authorizationヘッダーが無い・形式違い・検証に落ちる場合はいずれも401。"""
        self.assertEqual(self.sign_in(headers={}).status_code, 401)
        self.assertEqual(self.sign_in(headers={"authorization": "Basic abc"}).status_code, 401)
        self.assertEqual(self.sign_in(headers={"authorization": "Bearer a b"}).status_code, 401)
        self.assertEqual(self.sign_in("forged").status_code, 401)
        self.assertEqual(self.state["requests"], [])

    def test_issues_session_and_records_the_mapping(self):
        """検証済みの本人だけを発行口へ渡し、Cookieを転送して対応表と記録を残す。"""
        response = self.sign_in()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("inner_session=issued", response.headers["set-cookie"])
        self.assertEqual(response.headers["cache-control"], "no-store")

        self.assertEqual(len(self.state["requests"]), 1)
        forwarded = self.state["requests"][0]
        self.assertEqual(forwarded.url.path, "/api/auth/sso/issue")
        self.assertEqual(forwarded.headers["x-sso-issuer-secret"], self.secret)
        self.assertEqual(json.loads(forwarded.content), {
            "external_id": self.oid, "login": "alice@example.com",
            "tenant_id": self.tenant, "lifetime_seconds": 900,
        })

        mapping = self.rows("app_users")
        self.assertEqual(len(mapping), 1)
        self.assertEqual(mapping[0]["user_id"], self.user_id)
        self.assertEqual(mapping[0]["tenant_id"], self.tenant)
        events = self.rows("sso_events")
        self.assertEqual([event["event"] for event in events], ["session_issued"])
        self.assertEqual(events[0]["user_id"], self.user_id)

    def test_repeated_login_keeps_one_mapping_row(self):
        """同じEntra利用者が入り直しても、対応表は1行のまま更新される。"""
        self.assertEqual(self.sign_in().status_code, 200)
        self.assertEqual(self.sign_in().status_code, 200)
        self.assertEqual(len(self.rows("app_users")), 1)
        self.assertEqual(len(self.rows("sso_events")), 2)

    def test_login_conflict_is_refused_and_recorded(self):
        """inner.pjがログイン名の衝突を返したら409を返し、衝突の事実を記録する。"""
        self.state["status"] = 409
        response = self.sign_in()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.rows("app_users"), [])
        events = self.rows("sso_events")
        self.assertEqual([event["event"] for event in events], ["login_conflict"])
        self.assertIsNone(events[0]["user_id"])

    def test_mapping_mismatch_is_refused(self):
        """同じEntra利用者に別のinner.pj利用者が返ってきたら、黙って付け替えずに409。"""
        self.assertEqual(self.sign_in().status_code, 200)
        self.state["user_id"] = str(uuid4())
        self.assertEqual(self.sign_in().status_code, 409)
        mapping = self.rows("app_users")
        self.assertEqual(len(mapping), 1)
        self.assertEqual(mapping[0]["user_id"], self.user_id)

    def test_configuration_error_is_not_reported_as_an_outage(self):
        """共有シークレットの不一致や寿命の範囲外は、障害（503）ではなく設定ミス（500）とする。"""
        for status in (403, 422):
            with self.subTest(status=status):
                self.state["status"] = status
                with self.assertLogs("outer.pj", level="ERROR"):
                    self.assertEqual(self.sign_in().status_code, 500)

    def test_unreachable_inner_is_service_unavailable(self):
        """inner.pjへ届かないときは503とし、401と混ぜない。"""
        self.state["offline"] = True
        response = self.sign_in()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "認証サービスに接続できません。"})


if __name__ == "__main__":
    unittest.main()
