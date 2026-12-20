import os
import unittest
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
import psycopg

from app.database import create_pool
from app.main import create_app


def pool():
    """開かないままの接続プール。PostgreSQLを使わないテストで、起動処理を省くために渡す。"""
    return create_pool()


class LoginProxyTests(unittest.TestCase):
    """outer.pjがinner.pjへログインだけを中継することを確かめる。"""

    def test_version_is_returned_without_contacting_inner(self):
        """バージョン取得はouter.pj内で完結し、inner.pjを呼ばない。"""
        def inner(request: httpx.Request) -> httpx.Response:
            """呼ばれてはならないinner.pjの代役。"""
            self.fail(f"inner.pj was called: {request.url}")

        client = httpx.AsyncClient(transport=httpx.MockTransport(inner), base_url="http://inner-pj:8000")
        with TestClient(create_app(client, pool())) as outer:
            response = outer.get("/api/version")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"version": "0.1.0"})

    def test_only_login_is_forwarded_with_body_origin_and_cookie_response(self):
        """ログインだけを本文・Origin付きで中継し、Cookieと応答ヘッダを返す。他の認証APIは404。"""
        forwarded = []

        def inner(request: httpx.Request) -> httpx.Response:
            """中継された要求を記録し、Cookie付きの成功応答を返すinner.pjの代役。"""
            forwarded.append(request)
            return httpx.Response(
                200,
                json={"id": "user-1"},
                headers={
                    "set-cookie": "inner_session=token; HttpOnly; Path=/api; SameSite=lax",
                    "cache-control": "no-store",
                    "x-content-type-options": "nosniff",
                },
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(inner), base_url="http://inner-pj:8000")
        with TestClient(create_app(client, pool())) as outer:
            response = outer.post(
                "/api/auth/login", json={"login": "alice", "password": "secret"},
                headers={"Origin": "http://localhost:4200"},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"id": "user-1"})
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertIn("inner_session=token", response.headers["set-cookie"])
            self.assertEqual(outer.post(
                "/api/auth/register", headers={"Origin": "http://localhost:4200"},
            ).status_code, 404)
            self.assertEqual(outer.get("/api/auth/me").status_code, 404)

        self.assertEqual(len(forwarded), 1)
        self.assertEqual(str(forwarded[0].url), "http://inner-pj:8000/api/auth/login")
        self.assertEqual(forwarded[0].headers["origin"], "http://localhost:4200")
        self.assertEqual(forwarded[0].content, b'{"login":"alice","password":"secret"}')

    def test_relayed_cookie_is_not_reused_for_other_requests(self):
        """中継で受け取ったSet-Cookieを溜め込まない。溜め込むと他人のセッションで動いてしまう。"""
        seen = []

        def inner(request: httpx.Request) -> httpx.Response:
            """ログインではCookieを返し、以降の要求では受け取ったCookieを記録するinner.pjの代役。"""
            seen.append(request.headers.get("cookie"))
            if request.url.path == "/api/auth/login":
                return httpx.Response(200, json={"id": "user-1"}, headers={
                    "set-cookie": "inner_session=stolen; HttpOnly; Path=/api; SameSite=lax",
                })
            return httpx.Response(401, json={"detail": "ログインしてください。"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(inner), base_url="http://inner-pj:8000")
        with TestClient(create_app(client), headers={"Origin": "http://localhost:4200"}) as outer:
            self.assertEqual(outer.post(
                "/api/auth/login", json={"login": "alice", "password": "secret"},
            ).status_code, 200)
            outer.cookies.clear()
            self.assertEqual(outer.get("/api/areas-with-pins").status_code, 401)
        self.assertEqual(seen, [None, None])

    def test_inner_unavailable_returns_service_unavailable(self):
        """inner.pjへ接続できないときは503とエラーメッセージを返す。"""
        def inner(request: httpx.Request) -> httpx.Response:
            """接続できない状態を再現するinner.pjの代役。"""
            raise httpx.ConnectError("offline", request=request)

        client = httpx.AsyncClient(transport=httpx.MockTransport(inner), base_url="http://inner-pj:8000")
        with TestClient(create_app(client, pool()), headers={"Origin": "http://localhost:4200"}) as outer:
            response = outer.post("/api/auth/login", json={"login": "alice", "password": "secret"})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json(), {"detail": "認証サービスに接続できません。"})


class PinTests(unittest.TestCase):
    """pinが、領域の確認・テナント内共有・本人のみ削除を満たすことを確かめる。PostgreSQLの起動が必要。"""

    @classmethod
    def setUpClass(cls):
        """テスト専用のテナントと利用者を用意し、inner.pjの代役を差し込んだアプリを起動する。"""
        cls.tenant = f"tenant-{uuid4().hex}"
        cls.other = f"tenant-{uuid4().hex}"
        cls.alice = {"id": str(uuid4()), "login": "alice", "tenant_id": cls.tenant}
        cls.bob = {"id": str(uuid4()), "login": "bob", "tenant_id": cls.tenant}
        cls.carol = {"id": str(uuid4()), "login": "carol", "tenant_id": cls.other}
        cls.state = {"user": cls.alice, "areas": {}, "offline": False}

        def inner(request: httpx.Request) -> httpx.Response:
            """認証状態と領域の見え方だけを再現するinner.pjの代役。"""
            if cls.state["offline"]:
                raise httpx.ConnectError("offline", request=request)
            user = cls.state["user"]
            if user is None:
                return httpx.Response(401, json={"detail": "ログインしてください。"})
            path = request.url.path
            if path == "/api/auth/me":
                return httpx.Response(200, json={**user, "expires_at": "2026-12-31T00:00:00Z"})
            if path == "/api/areas":
                items = [
                    {"id": area_id, "tenant_id": tenant, "user_id": user["id"],
                     "user_login": user["login"], "name": area_id, "created_at": "2026-12-20T00:00:00Z"}
                    for area_id, tenant in cls.state["areas"].items() if tenant == user["tenant_id"]
                ]
                return httpx.Response(200, json={"items": items, "has_more": False})
            area_id = path.removeprefix("/api/areas/")
            if cls.state["areas"].get(area_id) == user["tenant_id"]:
                return httpx.Response(200, json={"id": area_id, "tenant_id": user["tenant_id"]})
            return httpx.Response(404, json={"detail": "領域が見つかりません。"})

        cls.client_for_inner = httpx.AsyncClient(
            transport=httpx.MockTransport(inner), base_url="http://inner-pj:8000",
        )
        cls.client = TestClient(
            create_app(cls.client_for_inner), headers={"Origin": "http://localhost:4200"},
        )
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        """テストで作った行を消し、クライアントを閉じる。"""
        try:
            with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
                for table in ("pins", "app_users"):
                    connection.execute(
                        f"DELETE FROM {table} WHERE tenant_id = ANY(%s)", ([cls.tenant, cls.other],),
                    )
        finally:
            cls.client.__exit__(None, None, None)

    def setUp(self):
        """各テストの前に、実行者をアリスへ、領域を1件だけの状態へ戻す。"""
        self.area = f"area-{uuid4().hex}"
        self.state["user"] = self.alice
        self.state["areas"] = {self.area: self.tenant}
        self.state["offline"] = False

    def sign_in(self, user):
        """以降のリクエストの実行者を切り替える。"""
        self.state["user"] = user

    def post_pin(self, text, area_id=None):
        """pinを1件刺し、応答を返す。"""
        response = self.client.post(f"/api/areas/{area_id or self.area}/pins", json={"text": text})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_pins_are_shared_in_tenant_and_hidden_across_tenants(self):
        """同じテナントなら他人のpinも領域に合成され、別テナントからは見えない。"""
        first = self.post_pin("アリスの目印")
        self.assertEqual(first["tenant_id"], self.tenant)
        self.assertEqual(first["user_id"], self.alice["id"])
        self.sign_in(self.bob)
        self.post_pin("ボブの目印")
        items = self.client.get("/api/areas-with-pins").json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual([pin["text"] for pin in items[0]["pins"]], ["ボブの目印", "アリスの目印"])
        self.sign_in(self.carol)
        self.assertEqual(self.client.get("/api/areas-with-pins").json(), {"items": [], "has_more": False})

    def test_pin_requires_a_visible_area(self):
        """存在しない領域や別テナントの領域には刺せない。inner.pjの404をそのまま返す。"""
        self.assertEqual(self.client.post(
            f"/api/areas/area-{uuid4().hex}/pins", json={"text": "無い領域"},
        ).status_code, 404)
        self.sign_in(self.carol)
        response = self.client.post(f"/api/areas/{self.area}/pins", json={"text": "別テナント"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "領域が見つかりません。"})

    def test_only_the_author_can_delete_within_the_tenant(self):
        """削除できるのは本人だけ。同一テナントの他人は403、別テナントは存在を伏せて404。"""
        pin = self.post_pin("消せるのは本人だけ")
        self.sign_in(self.bob)
        self.assertEqual(self.client.delete(f'/api/pins/{pin["id"]}').status_code, 403)
        self.sign_in(self.carol)
        self.assertEqual(self.client.delete(f'/api/pins/{pin["id"]}').status_code, 404)
        self.sign_in(self.alice)
        self.assertEqual(self.client.delete(f'/api/pins/{pin["id"]}').status_code, 204)
        self.assertEqual(self.client.delete(f'/api/pins/{pin["id"]}').status_code, 404)

    def test_unauthenticated_and_unavailable_are_not_mixed(self):
        """未認証は401、inner.pjへ届かないときは503。混ぜて返さない。"""
        self.sign_in(None)
        self.assertEqual(self.client.get("/api/areas-with-pins").status_code, 401)
        self.assertEqual(self.client.post(
            f"/api/areas/{self.area}/pins", json={"text": "未認証"},
        ).status_code, 401)
        self.state["offline"] = True
        self.assertEqual(self.client.get("/api/areas-with-pins").status_code, 503)

    def test_input_and_origin_are_checked_by_outer(self):
        """入力不正は422、許可外のOriginは403。outer.pj自身の書き込みなので中継先任せにしない。"""
        for body in ({"text": "   "}, {"text": "x" * 201}, {}):
            with self.subTest(body=body):
                self.assertEqual(self.client.post(
                    f"/api/areas/{self.area}/pins", json=body,
                ).status_code, 422)
        self.assertEqual(self.client.post(
            f"/api/areas/{self.area}/pins", json={"text": "許可外"},
            headers={"Origin": "https://other.example"},
        ).status_code, 403)
        self.assertEqual(self.client.get("/api/areas-with-pins?limit=101").status_code, 422)

    def test_user_is_recorded_for_the_migration_bridge(self):
        """書き込みのたびに、移植時の差し替え用の対応表へ実行者を記録する。"""
        self.post_pin("対応表に残る")
        with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
            found = connection.execute(
                "SELECT tenant_id, external_user_ref FROM app_users WHERE user_id = %s",
                (self.alice["id"],),
            ).fetchone()
        self.assertEqual(found, (self.tenant, None))


if __name__ == "__main__":
    unittest.main()
