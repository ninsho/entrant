"""outer.pj: バージョンを返し、ログイン要求をinner.pjへ中継する。"""

from contextlib import asynccontextmanager
import os

from fastapi import FastAPI, Request, Response
import httpx


def create_app(inner_client: httpx.AsyncClient | None = None) -> FastAPI:
    """outer.pjのアプリを組み立てる。テストではinner.pjへのクライアントを差し替える。"""
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        """inner.pjへのHTTPクライアントを用意し、自前で作った場合は終了時に閉じる。"""
        client = inner_client or httpx.AsyncClient(
            base_url=os.environ.get("INNER_PJ_URL", "http://inner-pj:8000"),
            timeout=httpx.Timeout(5.0, connect=2.0),
        )
        application.state.inner_client = client
        try:
            yield
        finally:
            if inner_client is None:
                await client.aclose()

    application = FastAPI(title="outer.pj", version="0.1.0", lifespan=lifespan)

    @application.get("/healthz", include_in_schema=False)
    def health():
        """死活監視用。outer.pj単体の応答を返す。"""
        return {"status": "ok"}

    @application.get("/api/version")
    def version(request: Request):
        """outer.pj自身のバージョンを返す。inner.pjへは問い合わせない。"""
        return {"version": request.app.version}

    @application.post(
        "/api/auth/login",
        openapi_extra={"requestBody": {
            "required": True,
            "content": {"application/json": {"schema": {
                "type": "object",
                "required": ["login", "password"],
                "properties": {"login": {"type": "string"}, "password": {"type": "string"}},
            }}},
        }},
    )
    async def login(request: Request):
        """ログイン要求をinner.pjへ中継し、Cookieと主要ヘッダを引き継いで返す。"""
        headers = {
            name: request.headers[name]
            for name in ("content-type", "origin", "accept")
            if name in request.headers
        }
        try:
            upstream = await request.app.state.inner_client.post(
                "/api/auth/login", content=await request.body(), headers=headers,
            )
        except httpx.RequestError:
            return Response(
                content='{"detail":"認証サービスに接続できません。"}',
                status_code=503, media_type="application/json",
            )

        response = Response(content=upstream.content, status_code=upstream.status_code)
        for name in ("content-type", "cache-control", "x-content-type-options"):
            if name in upstream.headers:
                response.headers[name] = upstream.headers[name]
        for cookie in upstream.headers.get_list("set-cookie"):
            response.headers.append("set-cookie", cookie)
        return response

    return application


app = create_app()
