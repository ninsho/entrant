from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator


class Credentials(BaseModel):
    login: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(min_length=8, max_length=128)

    @field_validator("login", mode="before")
    @classmethod
    def trim_login(cls, value):
        return value.strip() if isinstance(value, str) else value


class UserInfo(BaseModel):
    id: str
    login: str


class AuthInfo(UserInfo):
    expires_at: datetime


class AuthEvent(BaseModel):
    id: str
    event: Literal["login_success", "login_failure", "logout"]
    occurred_at: datetime


class HistoryPage(BaseModel):
    items: list[AuthEvent]
    has_more: bool
