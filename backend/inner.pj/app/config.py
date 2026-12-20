from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    jwt_secret: SecretStr = Field(min_length=32)
    auth_mode: Literal["password", "sso"] = "password"
    jwt_issuer: str = "inner.pj"
    jwt_audience: str = "inner-api"
    token_lifetime_seconds: int = Field(default=3600, ge=1)
    mongo_url: str = "mongodb://localhost:27017"
    mongo_database: str = "inner"
    redis_url: str = "redis://localhost:6379/0"
    revocation_key: str = "revoked_tokens"
    allowed_origins: list[str] = ["http://localhost:4200", "http://127.0.0.1:4200"]
    cookie_secure: bool = False


COOKIE_NAME = "inner_session"
COOKIE_PATH = "/api"
