from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pymongo.errors import PyMongoError
from redis.exceptions import RedisError

from .areas import router as areas_router
from .auth import password_router, router, sso_router
from .config import Settings
from .database import connect


def create_app(settings: Settings | None = None) -> FastAPI:
    """設定を受け取りFastAPIアプリを組み立てる。テストでは設定を差し替えて使う。"""
    effective_settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        """起動時に接続を張り、終了時に閉じる。"""
        store = connect(effective_settings)
        application.state.resources = store
        try:
            yield
        finally:
            store.redis.close()
            store.mongo.close()

    application = FastAPI(title="inner.pj", lifespan=lifespan)
    application.include_router(router)
    application.include_router(areas_router)
    if effective_settings.auth_mode == "password":
        application.include_router(password_router)
    else:
        application.include_router(sso_router)

    @application.middleware("http")
    async def protect_requests(request: Request, call_next):
        """更新系リクエストのOriginを検査し、応答にキャッシュ抑止とnosniffを付ける。"""
        sso_issue = effective_settings.auth_mode == "sso" and request.url.path == "/api/auth/sso/issue"
        if request.url.path.startswith("/api/") and request.method not in {"GET", "HEAD", "OPTIONS"} and not sso_issue:
            origins = request.app.state.resources.settings.allowed_origins
            if request.headers.get("origin") not in origins:
                return JSONResponse({"detail": "許可されていないアクセス元です。"}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @application.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        """入力検証エラーを、入力値を含めない形に整えて422で返す。"""
        # 検証エラーの input にはパスワードを含み得るため、そのまま返さない。
        errors = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @application.exception_handler(PyMongoError)
    async def database_error(_: Request, __: PyMongoError):
        """データベース障害を503として返す。"""
        return JSONResponse({"detail": "データベースに接続できません。"}, status_code=503)

    @application.exception_handler(RedisError)
    async def redis_error(_: Request, __: RedisError):
        """認証基盤（Redis）の障害を503として返す。"""
        return JSONResponse({"detail": "認証基盤に接続できません。"}, status_code=503)

    @application.get("/healthz", include_in_schema=False)
    def health(request: Request):
        """MongoDBとRedisへの到達を確認する死活監視用のエンドポイント。"""
        store = request.app.state.resources
        store.mongo.admin.command("ping")
        store.redis.ping()
        return {"status": "ok"}

    return application


app = create_app()
