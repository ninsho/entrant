from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator


class Credentials(BaseModel):
    """登録とログインで受け取る資格情報。"""

    #: ログイン名。前後の空白は検証前に取り除く。
    login: str = Field(min_length=1, max_length=64)
    #: パスワード。ログや応答へ出さないためSecretStrで保持する。
    password: SecretStr = Field(min_length=8, max_length=128)

    @field_validator("login", mode="before")
    @classmethod
    def trim_login(cls, value):
        """ログイン名の前後の空白を取り除く。文字列以外はそのまま通す。"""
        return value.strip() if isinstance(value, str) else value


class UserInfo(BaseModel):
    """外部へ返すユーザーの最小情報。"""

    #: ユーザーID。
    id: str
    #: ログイン名。
    login: str


class AuthInfo(UserInfo):
    """ユーザー情報にセッションの期限を添えたもの。"""

    #: 現在のトークンが失効する時刻。
    expires_at: datetime


class AuthEvent(BaseModel):
    """履歴として記録する認証イベント1件。"""

    #: イベントID。
    id: str
    #: イベント種別。
    event: Literal["login_success", "login_failure", "logout"]
    #: 発生時刻。
    occurred_at: datetime


class HistoryPage(BaseModel):
    """履歴取得の1ページ分の応答。"""

    #: このページに含まれるイベント。
    items: list[AuthEvent]
    #: さらに続きがあるかどうか。
    has_more: bool
