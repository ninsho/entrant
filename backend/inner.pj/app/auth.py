from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pymongo.errors import DuplicateKeyError

from .config import COOKIE_NAME, COOKIE_PATH
from .database import Resources
from .models import AuthEvent, AuthInfo, Credentials, HistoryPage, UserInfo
from .security import Identity, dummy_hash, issue_token, passwords, require_identity, resources, verify_password


router = APIRouter(prefix="/api/auth", tags=["認証"])
password_router = APIRouter(prefix="/api/auth", tags=["認証"])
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
        user["password_hash"] if user else dummy_hash, body.password.get_secret_value(),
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
