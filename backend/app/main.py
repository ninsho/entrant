"""outer.pj: バージョンとpinを扱い、ログイン要求をinner.pjへ中継する。"""

from contextlib import asynccontextmanager
import json
import os

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
import httpx
from psycopg import OperationalError
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from .database import create_pool, prepare
from .identity import send_to_inner
from .pins import router as pins_router


def allowed_origins() -> list[str]:
    """更新系で受け入れるOriginの一覧を環境変数から読む。inner.pjと同じ値をそのまま使う。"""
    try:
        origins = json.loads(os.environ.get("ALLOWED_ORIGINS", "[]"))
    except ValueError:
        return []
    return [origin for origin in origins if isinstance(origin, str)]


def create_app(
    inner_client: httpx.AsyncClient | None = None,
    connection_pool: AsyncConnectionPool | None = None,
) -> FastAPI:
    """outer.pjのアプリを組み立てる。テストでは中継先と接続プールを差し替える。"""
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        """inner.pjへのHTTPクライアントとPostgreSQLの接続を用意し、自前で作った分は閉じる。"""
        client = inner_client or httpx.AsyncClient(
            base_url=os.environ.get("INNER_PJ_URL", "http://inner-pj:8000"),
            timeout=httpx.Timeout(5.0, connect=2.0),
        )
        pool = connection_pool or create_pool()
        application.state.inner_client = client
        application.state.pool = pool
        try:
            if connection_pool is None:
                await pool.open(wait=True, timeout=10)
                await prepare(pool)
            yield
        finally:
            if connection_pool is None:
                await pool.close()
            if inner_client is None:
                await client.aclose()

    application = FastAPI(title="outer.pj", version="0.1.0", lifespan=lifespan)
    application.include_router(pins_router)

    @application.middleware("http")
    async def protect_requests(request: Request, call_next):
        """更新系リクエストのOriginを検査する。outer.pj自身も書き込みを持つため、中継先任せにしない。"""
        if request.url.path.startswith("/api/") and request.method not in {"GET", "HEAD", "OPTIONS"}:
            if request.headers.get("origin") not in allowed_origins():
                return JSONResponse({"detail": "許可されていないアクセス元です。"}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @application.exception_handler(OperationalError)
    async def database_error(_: Request, __: OperationalError):
        """PostgreSQLの障害を503として返す。"""
        return JSONResponse({"detail": "データベースに接続できません。"}, status_code=503)

    @application.exception_handler(PoolTimeout)
    async def pool_timeout(_: Request, __: PoolTimeout):
        """接続待ちで時間切れになった場合も503として返す。"""
        return JSONResponse({"detail": "データベースに接続できません。"}, status_code=503)

    @application.get("/healthz", include_in_schema=False)
    async def health(request: Request):
        """死活監視用。PostgreSQLへの到達だけを確認し、inner.pjへは問い合わせない。"""
        async with request.app.state.pool.connection() as connection:
            await connection.execute("SELECT 1")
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
            upstream = await send_to_inner(
                request.app.state.inner_client, "POST", "/api/auth/login",
                content=await request.body(), headers=headers,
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
