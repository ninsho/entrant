"""outer.pj で Entra の API アクセストークンだけを検証する。"""

from dataclasses import dataclass
import logging
import re
import time
from uuid import UUID

from fastapi import HTTPException
import httpx
import jwt


logger = logging.getLogger("outer.pj.entra")

#: 未知のkidを理由にJWKSを取り直す最短間隔（秒）。
KEY_REFRESH_INTERVAL = 60


@dataclass(frozen=True)
class EntraIdentity:
    """検証済みアクセストークンに含まれる利用者情報。"""

    #: Entra のユーザーオブジェクト ID。
    oid: str
    #: 発行元テナント ID。
    tenant_id: str
    #: inner.pj に渡すメール形式のログイン名。
    login: str


class EntraVerifier:
    """テナント固有の公開鍵をキャッシュし、トークンの署名と宛先を検査する。"""

    def __init__(self, tenant_id: str, api_client_id: str, spa_client_id: str,
                 scope: str, client: httpx.AsyncClient):
        """信頼するテナント、API、画面アプリ、委任スコープを固定する。"""
        self.tenant_id = str(UUID(tenant_id))  # 信頼するテナント ID。
        self.api_client_id = str(UUID(api_client_id))  # API の宛先 ID。
        self.spa_client_id = str(UUID(spa_client_id))  # 許可する画面アプリ ID。
        self.scope = scope  # API が要求する委任スコープ。
        self.client = client  # 公開鍵取得用の HTTP クライアント。
        self.issuer = f"https://login.microsoftonline.com/{self.tenant_id}/v2.0"  # 発行元。
        self.keys: dict[str, dict] = {}  # kid ごとの公開鍵。
        self.keys_expires_at = 0.0  # 公開鍵キャッシュの期限。
        self.keys_retry_after = 0.0  # 次に取り直してよい時刻。偽のkidによる取得の連打を防ぐ。

    async def refresh_keys(self) -> None:
        """OpenID 設定から JWKS の場所を得て、公開鍵を読み直す。"""
        # 成否にかかわらず次回まで間を置く。失敗時に連打しないためでもある。
        self.keys_retry_after = time.monotonic() + KEY_REFRESH_INTERVAL
        try:
            metadata = await self.client.get(f"{self.issuer}/.well-known/openid-configuration")
            metadata.raise_for_status()
            configuration = metadata.json()
            uri = configuration["jwks_uri"]
            if configuration["issuer"] != self.issuer or not uri.startswith(
                f"https://login.microsoftonline.com/{self.tenant_id}/"
            ):
                raise ValueError("Unexpected OpenID metadata")
            response = await self.client.get(uri)
            response.raise_for_status()
            keys = response.json()["keys"]
            if not isinstance(keys, list):
                raise ValueError("Invalid JWKS")
            self.keys = {
                key["kid"]: key for key in keys
                if isinstance(key, dict) and key.get("kty") == "RSA"
                and key.get("use", "sig") == "sig" and key.get("alg", "RS256") == "RS256"
                and isinstance(key.get("kid"), str)
            }
            if not self.keys:
                raise ValueError("Empty JWKS")
            self.keys_expires_at = time.monotonic() + 3600
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise HTTPException(503, "Entra の公開鍵を取得できません。") from exc

    async def verify(self, token: str) -> EntraIdentity:
        """署名・期限・発行元・宛先・呼び出し元・スコープを確認する。"""
        if len(token) > 16384:
            raise HTTPException(401, "認証情報が無効です。")
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
                raise ValueError("Invalid token header")
            kid = header["kid"]
            if (kid not in self.keys or time.monotonic() >= self.keys_expires_at) \
                    and time.monotonic() >= self.keys_retry_after:
                await self.refresh_keys()
            if not self.keys:
                # 鍵が1本も無いのは利用者の問題ではなく、こちら側の障害。
                raise HTTPException(503, "Entra の公開鍵を取得できません。")
            key_data = self.keys.get(kid)
            if key_data is None:
                raise ValueError("Unknown signing key")
            if key_data.get("issuer", self.issuer) != self.issuer:
                raise ValueError("Invalid signing key issuer")
            key = jwt.PyJWK.from_dict(key_data, algorithm="RS256").key
            claims = jwt.decode(
                token, key, algorithms=["RS256"], audience=self.api_client_id,
                issuer=self.issuer, options={
                    "require": ["aud", "iss", "exp", "iat", "nbf", "tid", "oid", "ver", "azp", "scp"],
                    "strict_aud": True,
                },
            )
            if claims["ver"] != "2.0" or str(UUID(claims["tid"])) != self.tenant_id:
                raise ValueError("Invalid tenant or token version")
            oid = str(UUID(claims["oid"]))
        except HTTPException:
            raise
        except (jwt.PyJWTError, ValueError, KeyError, TypeError, AttributeError) as exc:
            logger.warning("Entra トークンの検証に失敗しました: %s: %s", type(exc).__name__, exc)
            raise HTTPException(401, "認証情報が無効、または期限切れです。") from exc

        if not isinstance(claims["azp"], str) or not isinstance(claims["scp"], str):
            raise HTTPException(401, "認証情報が無効です。")
        if claims["azp"] != self.spa_client_id or self.scope not in claims["scp"].split():
            logger.warning("想定外の呼び出し元またはスコープです: azp=%s scp=%s", claims["azp"], claims["scp"])
            raise HTTPException(403, "このアプリのアクセス権限がありません。")
        login = claims.get("preferred_username") or claims.get("upn")
        if not isinstance(login, str) or len(login) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", login):
            raise HTTPException(409, "Entra のログイン名をメール形式で取得できません。")
        return EntraIdentity(oid, self.tenant_id, login)
