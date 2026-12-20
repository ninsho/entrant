from datetime import UTC, datetime
import hmac
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pymongo.errors import DuplicateKeyError

from .config import COOKIE_NAME, COOKIE_PATH
from .database import Resources
from .models import AuthEvent, AuthInfo, Credentials, HistoryPage, SsoIssueInput, UserInfo
from .security import Identity, dummy_hash, issue_token, passwords, require_identity, resources, verify_password


router = APIRouter(prefix="/api/auth", tags=["認証"])
password_router = APIRouter(prefix="/api/auth", tags=["認証"])
sso_router = APIRouter(prefix="/api/auth", tags=["認証"])
Store = Annotated[Resources, Depends(resources)]
CurrentUser = Annotated[Identity, Depends(require_identity)]


def record_event(store: Resources, user_id: str | None, event: str):
    """認証イベントを履歴として1件記録する。"""
    store.db.auth_events.insert_one({
        "_id": str(uuid4()), "user_id": user_id,
        "event": event, "occurred_at": datetime.now(UTC),
    })


def auth_info(user: dict, claims: dict) -> AuthInfo:
    """ユーザー文書とクレームから、応答用のAuthInfoを組み立てる。"""
    return AuthInfo(
        id=user["_id"], login=user["login"], tenant_id=user["tenant_id"],
        expires_at=datetime.fromtimestamp(claims["exp"], UTC),
    )


@router.get("/config")
def auth_config(store: Store):
    """有効な認証方式を返す。画面はこれを見て表示を切り替える。"""
    return {"mode": store.settings.auth_mode}


@password_router.post("/register", status_code=201, response_model=UserInfo)
def register(body: Credentials, store: Store):
    """ユーザーを新規登録する。ログイン名が重複していれば409。"""
    user = {
        "_id": str(uuid4()), "login": body.login,
        "tenant_id": store.settings.default_tenant,
        "auth_source": "password",
        "password_hash": passwords.hash(body.password.get_secret_value()),
        "created_at": datetime.now(UTC),
    }
    try:
        store.db.users.insert_one(user)
    except DuplicateKeyError as exc:
        raise HTTPException(409, "このログイン名は登録済みです。") from exc
    return UserInfo(id=user["_id"], login=user["login"], tenant_id=user["tenant_id"])


@password_router.post("/login", response_model=AuthInfo)
def login(body: Credentials, response: Response, store: Store):
    """パスワードを照合し、成功ならトークンをCookieへ設定する。失敗は理由を伏せて401。"""
    user = store.db.users.find_one({"login": body.login})
    valid = verify_password(
        user.get("password_hash", dummy_hash) if user else dummy_hash,
        body.password.get_secret_value(),
    )
    if not user or not valid:
        record_event(store, user["_id"] if user else None, "login_failure")
        raise HTTPException(401, "ログイン名またはパスワードが違います。")
    # 発行時には失効一覧へ追加しないが、認証基盤への接続は確認する。
    store.redis.ping()
    if passwords.check_needs_rehash(user["password_hash"]):
        store.db.users.update_one({"_id": user["_id"]}, {"$set": {
            "password_hash": passwords.hash(body.password.get_secret_value()),
        }})
    token, claims = issue_token(user["_id"], user["tenant_id"], store.settings)
    record_event(store, user["_id"], "login_success")
    response.set_cookie(
        COOKIE_NAME, token, httponly=True, secure=store.settings.cookie_secure,
        samesite="lax", path=COOKIE_PATH, max_age=store.settings.token_lifetime_seconds,
    )
    return auth_info(user, claims)


def require_issuer_secret(
    store: Store, x_sso_issuer_secret: Annotated[str | None, Header()] = None,
):
    """outer.pj 専用の共有シークレットを確かめる。

    依存として先に働かせることで、本文の検証より前に拒否する。
    後に回すと、シークレットを知らない相手へ本文の項目名を422で教えてしまう。
    """
    configured = store.settings.sso_issuer_secret
    if configured is None or not x_sso_issuer_secret or not hmac.compare_digest(
        x_sso_issuer_secret, configured.get_secret_value(),
    ):
        raise HTTPException(403, "許可されていないアクセスです。")


@sso_router.post(
    "/sso/issue", response_model=AuthInfo, include_in_schema=False,
    dependencies=[Depends(require_issuer_secret)],
)
def issue_sso_session(body: SsoIssueInput, response: Response, store: Store):
    """outer.pj が検証した本人について、短命セッションを発行する。"""
    try:
        UUID(body.external_id)
        UUID(body.tenant_id)
    except ValueError as exc:
        raise HTTPException(422, "利用者の識別子が無効です。") from exc
    if "@" not in body.login or any(char.isspace() for char in body.login):
        raise HTTPException(422, "ログイン名はメール形式で指定してください。")

    user = store.db.users.find_one({"tenant_id": body.tenant_id, "external_id": body.external_id})
    if user is None:
        user = {
            "_id": str(uuid4()), "login": body.login, "tenant_id": body.tenant_id,
            "external_id": body.external_id, "auth_source": "sso", "created_at": datetime.now(UTC),
        }
        try:
            store.db.users.insert_one(user)
        except DuplicateKeyError as exc:
            # 同じ external_id の並行作成だけを再取得し、login の衝突は停止する。
            user = store.db.users.find_one({"tenant_id": body.tenant_id, "external_id": body.external_id})
            if user is None:
                raise HTTPException(409, "このログイン名は既に使用されています。") from exc
    if user.get("auth_source") != "sso":
        raise HTTPException(409, "このログイン名は既に使用されています。")
    if user["login"] != body.login:
        try:
            store.db.users.update_one({"_id": user["_id"]}, {"$set": {"login": body.login}})
        except DuplicateKeyError as exc:
            raise HTTPException(409, "このログイン名は既に使用されています。") from exc
        user["login"] = body.login
    store.redis.ping()
    lifetime = min(body.lifetime_seconds, store.settings.token_lifetime_seconds)
    token, claims = issue_token(user["_id"], user["tenant_id"], store.settings, lifetime)
    record_event(store, user["_id"], "login_success")
    response.set_cookie(
        COOKIE_NAME, token, httponly=True, secure=store.settings.cookie_secure,
        samesite="lax", path=COOKIE_PATH, max_age=lifetime,
    )
    return auth_info(user, claims)


@router.get("/me", response_model=AuthInfo)
def me(identity: CurrentUser):
    """現在のセッションのユーザー情報と期限を返す。"""
    return auth_info(identity.user, identity.claims)


@router.post("/logout", status_code=204)
def logout(identity: CurrentUser, store: Store, response: Response):
    """現在のトークンを失効させ、期限切れの失効記録を掃除してCookieを削除する。"""
    now = int(datetime.now(UTC).timestamp())
    with store.redis.pipeline(transaction=True) as pipeline:
        pipeline.zadd(store.settings.revocation_key, {identity.claims["sid"]: identity.claims["exp"]})
        pipeline.zremrangebyscore(store.settings.revocation_key, "-inf", now)
        pipeline.execute()
    record_event(store, identity.user["_id"], "logout")
    response.delete_cookie(
        COOKIE_NAME, path=COOKIE_PATH, httponly=True,
        secure=store.settings.cookie_secure, samesite="lax",
    )


@router.get("/history", response_model=HistoryPage)
def history(
    identity: CurrentUser, store: Store,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """実行者本人の認証履歴を新しい順に返す。limit+1件読み、続きの有無を判定する。"""
    entries = list(store.db.auth_events.find({"user_id": identity.user["_id"]})
                   .sort([("occurred_at", -1), ("_id", -1)]).skip(offset).limit(limit + 1))
    return HistoryPage(
        items=[AuthEvent(id=entry["_id"], event=entry["event"], occurred_at=entry["occurred_at"])
               for entry in entries[:limit]],
        has_more=len(entries) > limit,
    )
