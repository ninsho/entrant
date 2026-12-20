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
    #: 所属テナントのID。
    tenant_id: str


class AuthInfo(UserInfo):
    """ユーザー情報にセッションの期限を添えたもの。"""

    #: 現在のトークンが失効する時刻。
    expires_at: datetime


class SsoIssueInput(BaseModel):
    """outer.pj が検証した利用者に対するセッション発行要求。"""

    #: Entra 内で不変のユーザー識別子。
    external_id: str
    #: 表示と移植用のメール形式ログイン名。
    login: str = Field(min_length=3, max_length=254)
    #: 検証済みトークンのテナント ID。
    tenant_id: str
    #: 発行するセッションの寿命（秒）。
    lifetime_seconds: int = Field(ge=60, le=3600)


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


class AreaInput(BaseModel):
    """領域の作成で受け取る入力。"""

    #: 領域の名前。
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value):
        """名前の前後の空白を取り除く。文字列以外はそのまま通す。"""
        return value.strip() if isinstance(value, str) else value


class AreaInfo(BaseModel):
    """外部へ返す領域1件。所属テナントと作成者を両方示す。"""

    #: 領域ID。
    id: str
    #: この領域が属するテナントのID。
    tenant_id: str
    #: 作成したユーザーのID。
    user_id: str
    #: 作成者のログイン名。一覧で誰の領域か分かるようにする。
    user_login: str
    #: 領域の名前。
    name: str
    #: 作成時刻。
    created_at: datetime


class AreaPage(BaseModel):
    """領域取得の1ページ分の応答。"""

    #: このページに含まれる領域。
    items: list[AreaInfo]
    #: さらに続きがあるかどうか。
    has_more: bool
