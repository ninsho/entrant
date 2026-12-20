from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """環境変数と .env から読み込む設定値。"""

    #: 設定の読み込み元と、未知のキーを無視する方針。
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    #: JWTの署名鍵。32文字以上を必須とする。
    jwt_secret: SecretStr = Field(min_length=32)
    #: ユーザーの所属先が不明なときに割り当てるテナントID。パスワード認証での登録はここに入る。
    default_tenant: str = "default"
    #: 有効にする認証方式。パスワード認証かSSOかを切り替える。
    auth_mode: Literal["password", "sso"] = "password"
    #: outer.pj からの SSO セッション発行要求を認証する共有シークレット。
    sso_issuer_secret: SecretStr | None = None
    #: JWTの発行者（iss）。
    jwt_issuer: str = "inner.pj"
    #: JWTの想定利用者（aud）。
    jwt_audience: str = "inner-api"
    #: トークンの有効期間（秒）。
    token_lifetime_seconds: int = Field(default=3600, ge=1)
    #: MongoDBの接続先。
    mongo_url: str = "mongodb://localhost:27017"
    #: 利用するMongoDBのデータベース名。
    mongo_database: str = "inner"
    #: Redisの接続先。
    redis_url: str = "redis://localhost:6379/0"
    #: 失効済みトークンを保持するRedisキー。
    revocation_key: str = "revoked_tokens"
    #: 更新系リクエストで受け入れるOrigin。
    allowed_origins: list[str] = ["http://localhost:4200", "http://127.0.0.1:4200"]
    #: CookieにSecure属性を付けるか。HTTPS運用時にTrueとする。
    cookie_secure: bool = False


COOKIE_NAME = "inner_session"
COOKIE_PATH = "/api"
