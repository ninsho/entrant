from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException, Request
import jwt

from .config import COOKIE_NAME, Settings
from .database import Resources


passwords = PasswordHasher()
# 未登録名でもハッシュ照合を行い、失敗理由による処理時間の差を減らす。
dummy_hash = passwords.hash(uuid4().hex)


def verify_password(hashed: str, password: str) -> bool:
    """ハッシュとパスワードが一致するか調べる。不一致は例外ではなくFalseで返す。"""
    try:
        return passwords.verify(hashed, password)
    except VerificationError:
        return False


def issue_token(
    user_id: str, tenant_id: str, settings: Settings, lifetime_seconds: int | None = None,
) -> tuple[str, dict]:
    """ユーザー向けのJWTを発行し、トークン本体とクレームを返す。寿命は省略時に設定値を使う。"""
    now = int(datetime.now(UTC).timestamp())
    lifetime = lifetime_seconds or settings.token_lifetime_seconds
    claims = {
        "sub": user_id, "tid": tenant_id, "sid": str(uuid4()), "iat": now,
        "exp": now + lifetime,
        "iss": settings.jwt_issuer, "aud": settings.jwt_audience,
    }
    token = jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm="HS256")
    return token, claims


def resources(request: Request) -> Resources:
    """起動時に用意した接続一式をリクエストから取り出す依存関数。"""
    return request.app.state.resources


@dataclass
class Identity:
    """検証済みトークンから得た、リクエスト実行者の情報。"""

    #: MongoDBから取得したユーザー文書。
    user: dict
    #: 検証に通ったJWTのクレーム。
    claims: dict

    @property
    def tenant_id(self) -> str:
        """実行者が所属するテナントのID。データの絞り込みはこの値で行う。"""
        return self.user["tenant_id"]


def require_identity(request: Request) -> Identity:
    """CookieのJWTを検証し、実行者を特定する。失効・不正・ユーザー不在は401。"""
    store = resources(request)
    token = request.cookies.get(COOKIE_NAME)
    if not token or len(token) > 8192:
        raise HTTPException(401, "ログインしてください。")
    try:
        claims = jwt.decode(
            token, store.settings.jwt_secret.get_secret_value(), algorithms=["HS256"],
            issuer=store.settings.jwt_issuer, audience=store.settings.jwt_audience,
            options={"require": ["sub", "tid", "sid", "iat", "exp", "iss", "aud"], "strict_aud": True},
        )
        UUID(claims["sub"])
        UUID(claims["sid"])
    except (jwt.PyJWTError, ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(401, "認証情報が無効、または期限切れです。") from exc
    if store.redis.zscore(store.settings.revocation_key, claims["sid"]) is not None:
        raise HTTPException(401, "ログアウト済みです。")
    user = store.db.users.find_one({"_id": claims["sub"]})
    if user is None:
        raise HTTPException(401, "ログインしてください。")
    # 所属が変わった後の古いトークンで、別テナントのデータを読ませない。
    if claims["tid"] != user.get("tenant_id"):
        raise HTTPException(401, "認証情報が無効、または期限切れです。")
    return Identity(user, claims)
