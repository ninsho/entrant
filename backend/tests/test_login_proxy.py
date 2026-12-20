import unittest

from fastapi.testclient import TestClient
import httpx

from app.main import create_app


class LoginProxyTests(unittest.TestCase):
    """outer.pjがinner.pjへログインだけを中継することを確かめる。"""

    def test_version_is_returned_without_contacting_inner(self):
        """バージョン取得はouter.pj内で完結し、inner.pjを呼ばない。"""
        def inner(request: httpx.Request) -> httpx.Response:
            """呼ばれてはならないinner.pjの代役。"""
            self.fail(f"inner.pj was called: {request.url}")

        client = httpx.AsyncClient(transport=httpx.MockTransport(inner), base_url="http://inner-pj:8000")
        with TestClient(create_app(client)) as outer:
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
        with TestClient(create_app(client)) as outer:
            response = outer.post(
                "/api/auth/login", json={"login": "alice", "password": "secret"},
                headers={"Origin": "http://localhost:4200"},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"id": "user-1"})
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertIn("inner_session=token", response.headers["set-cookie"])
            self.assertEqual(outer.post("/api/auth/register").status_code, 404)
            self.assertEqual(outer.get("/api/auth/me").status_code, 404)

        self.assertEqual(len(forwarded), 1)
        self.assertEqual(str(forwarded[0].url), "http://inner-pj:8000/api/auth/login")
        self.assertEqual(forwarded[0].headers["origin"], "http://localhost:4200")
        self.assertEqual(forwarded[0].content, b'{"login":"alice","password":"secret"}')

    def test_inner_unavailable_returns_service_unavailable(self):
        """inner.pjへ接続できないときは503とエラーメッセージを返す。"""
        def inner(request: httpx.Request) -> httpx.Response:
            """接続できない状態を再現するinner.pjの代役。"""
            raise httpx.ConnectError("offline", request=request)

        client = httpx.AsyncClient(transport=httpx.MockTransport(inner), base_url="http://inner-pj:8000")
        with TestClient(create_app(client)) as outer:
            response = outer.post("/api/auth/login", json={"login": "alice", "password": "secret"})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json(), {"detail": "認証サービスに接続できません。"})


if __name__ == "__main__":
    unittest.main()
