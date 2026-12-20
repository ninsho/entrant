"""outer.pj: バージョンとpinを扱い、ログイン要求をinner.pjへ中継する。"""

from contextlib import asynccontextmanager
import json
import logging
import os
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
import httpx
from psycopg.errors import UniqueViolation
from psycopg import OperationalError
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from .database import create_pool, prepare
from .entra import EntraIdentity, EntraVerifier
from .identity import send_to_inner
from .pins import router as pins_router


logger = logging.getLogger("outer.pj")


def allowed_origins() -> list[str]:
    """更新系で受け入れるOriginの一覧を環境変数から読む。inner.pjと同じ値をそのまま使う。"""
    try:
        origins = json.loads(os.environ.get("ALLOWED_ORIGINS", "[]"))
    except ValueError:
        return []
    return [origin for origin in origins if isinstance(origin, str)]


def build_verifier(client: httpx.AsyncClient) -> EntraVerifier:
    """SSOモードに必要なEntraの設定を環境変数から読み、検証器を組み立てる。

    値が欠けたまま起動するとUUIDの解釈で落ち、原因が分からない。
    どの変数が未設定かをここで名指しする。
    """
    required = ("ENTRA_TENANT_ID", "ENTRA_API_CLIENT_ID", "ENTRA_SPA_CLIENT_ID")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise RuntimeError(f"AUTH_MODE=sso には {', '.join(missing)} の設定が必要です。")
    try:
        return EntraVerifier(
            os.environ["ENTRA_TENANT_ID"], os.environ["ENTRA_API_CLIENT_ID"],
            os.environ["ENTRA_SPA_CLIENT_ID"], os.environ.get("ENTRA_SCOPE", "access_as_user"),
            client,
        )
    except ValueError as exc:
        raise RuntimeError(f"ENTRA_* にUUIDでない値が設定されています: {exc}") from exc


def may_issue_session(identity: EntraIdentity) -> None:
    """そのEntra利用者へセッションを発行してよいかを確かめる関門。

    発行対象を「SSO検証を通った本人」に限ることは、呼び出し側が検証済みの
    EntraIdentityしか渡さないことで担保している。ここは、移植先で必要になる
    「admin権限の利用者には発行しない」という判定を足すための一箇所で、
    003のinner.pjにロールの概念は無いため常に通る。
    """
    return None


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
        entra_client = httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=2.0))
        application.state.entra_client = entra_client
        try:
            if os.environ.get("AUTH_MODE", "password") == "sso":
                application.state.entra_verifier = build_verifier(entra_client)
            if connection_pool is None:
                await pool.open(wait=True, timeout=10)
                await prepare(pool)
            yield
        finally:
            if connection_pool is None:
                await pool.close()
            if inner_client is None:
                await client.aclose()
            await entra_client.aclose()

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

    @application.get("/api/auth/sso/config")
    def sso_config():
        """画面へ公開してよい Entra アプリ設定だけを返す。"""
        if os.environ.get("AUTH_MODE", "password") != "sso":
            raise HTTPException(404)
        return {
            "tenant_id": os.environ["ENTRA_TENANT_ID"],
            "client_id": os.environ["ENTRA_SPA_CLIENT_ID"],
            "api_scope": f"api://{os.environ['ENTRA_API_CLIENT_ID']}/{os.environ.get('ENTRA_SCOPE', 'access_as_user')}",
            "redirect_uri": os.environ.get("ENTRA_REDIRECT_URI", "http://localhost:4200/"),
        }

    @application.post("/api/auth/sso")
    async def sso_login(request: Request):
        """Entra トークンを検証し、inner.pj の発行口から短命 Cookie を受け取る。"""
        if os.environ.get("AUTH_MODE", "password") != "sso":
            raise HTTPException(404)
        authorization = request.headers.get("authorization", "")
        if not authorization.startswith("Bearer ") or authorization.count(" ") != 1:
            raise HTTPException(401, "Entra のアクセストークンが必要です。")
        identity = await request.app.state.entra_verifier.verify(authorization.removeprefix("Bearer "))
        may_issue_session(identity)
        secret = os.environ.get("SSO_ISSUER_SECRET", "")
        if not secret:
            raise HTTPException(503, "SSO の発行設定がありません。")
        lifetime = int(os.environ.get("SSO_SESSION_LIFETIME_SECONDS", "900"))
        issue_body = {
            "external_id": identity.oid, "login": identity.login,
            "tenant_id": identity.tenant_id, "lifetime_seconds": lifetime,
        }
        try:
            upstream = await send_to_inner(
                request.app.state.inner_client, "POST", "/api/auth/sso/issue",
                content=json.dumps(issue_body).encode(),
                headers={"content-type": "application/json", "x-sso-issuer-secret": secret},
            )
        except httpx.RequestError as exc:
            raise HTTPException(503, "認証サービスに接続できません。") from exc
        if upstream.status_code == 409:
            async with request.app.state.pool.connection() as connection:
                await connection.execute(
                    "INSERT INTO sso_events (id, event, tenant_id, entra_oid) VALUES (%s, %s, %s, %s)",
                    (uuid4(), "login_conflict", identity.tenant_id, identity.oid),
                )
            raise HTTPException(409, "同じログイン名の利用者が既にいます。管理者に連絡してください。")
        if upstream.status_code != 200:
            logger.error(
                "inner.pj の発行口が %s を返しました: %s",
                upstream.status_code, upstream.text[:200],
            )
            if upstream.status_code in {403, 422}:
                # 共有シークレットの不一致や寿命の範囲外。障害ではなくouter.pj側の設定ミス。
                raise HTTPException(500, "SSO の発行設定が誤っています。")
            raise HTTPException(503, "認証サービスがセッションを発行できません。")
        user = upstream.json()
        try:
            UUID(user["id"])
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(503, "認証サービスの応答が無効です。") from exc
        async with request.app.state.pool.connection() as connection:
            try:
                saved = await connection.execute(
                    """
                    INSERT INTO app_users (user_id, tenant_id, entra_oid) VALUES (%s, %s, %s)
                    ON CONFLICT (entra_oid) DO UPDATE SET last_seen_at = now()
                    WHERE app_users.user_id = EXCLUDED.user_id
                      AND app_users.tenant_id = EXCLUDED.tenant_id
                    RETURNING user_id
                    """,
                    (user["id"], identity.tenant_id, identity.oid),
                )
                if await saved.fetchone() is None:
                    raise HTTPException(409, "利用者の対応付けが一致しません。")
                await connection.execute(
                    "INSERT INTO sso_events (id, event, tenant_id, entra_oid, user_id)"
                    " VALUES (%s, %s, %s, %s, %s)",
                    (uuid4(), "session_issued", identity.tenant_id, identity.oid, user["id"]),
                )
            except UniqueViolation as exc:
                raise HTTPException(409, "利用者の対応付けが一致しません。") from exc
        response = JSONResponse(user)
        for cookie in upstream.headers.get_list("set-cookie"):
            response.headers.append("set-cookie", cookie)
        return response

    return application


app = create_app()
