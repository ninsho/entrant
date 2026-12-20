"""inner.pjに問い合わせて実行者を特定する。outer.pjはJWTを自分で検証しない。"""

from dataclasses import dataclass

from fastapi import HTTPException, Request
import httpx


@dataclass(frozen=True)
class Identity:
    """inner.pjが認めた実行者の情報。"""

    #: inner.pjのユーザーID。
    user_id: str
    #: ログイン名。
    login: str
    #: 所属テナントのID。outer.pj側のデータはこの値で区切る。
    tenant_id: str


async def send_to_inner(
    client: httpx.AsyncClient, method: str, path: str,
    cookie: str | None = None, content: bytes | None = None, headers: dict | None = None,
) -> httpx.Response:
    """inner.pjへ1件送る。Cookieは呼び出しごとにここで決める。

    httpxは応答のSet-Cookieをクライアントへ溜め、以降の要求に自動で付ける。
    outer.pjは1つのクライアントを全利用者で共有するため、そのままでは
    ログイン中継で受け取ったセッションが他の利用者の要求に付いてしまう。
    そこで組み立て後のCookieヘッダを必ず上書きし、溜まった値を使わせない。
    """
    outgoing = client.build_request(method, path, content=content, headers=headers or {})
    outgoing.headers.pop("cookie", None)
    if cookie:
        outgoing.headers["cookie"] = cookie
    return await client.send(outgoing)


async def call_inner(request: Request, method: str, path: str) -> httpx.Response:
    """利用者のCookieだけを引き継いでinner.pjを呼ぶ。接続できなければ503。"""
    try:
        return await send_to_inner(
            request.app.state.inner_client, method, path, cookie=request.headers.get("cookie"),
        )
    except httpx.RequestError as exc:
        raise HTTPException(503, "認証サービスに接続できません。") from exc


def inner_detail(response: httpx.Response, fallback: str) -> str:
    """inner.pjの応答からエラー文言を取り出す。取り出せなければ既定の文言を使う。"""
    try:
        detail = response.json().get("detail")
    except ValueError:
        return fallback
    return detail if isinstance(detail, str) else fallback


def reject(response: httpx.Response) -> HTTPException:
    """inner.pjの失敗応答を、outer.pjが返す例外へ読み替える。401と503を混ぜない。"""
    if response.status_code == 401:
        return HTTPException(401, inner_detail(response, "ログインしてください。"))
    if response.status_code == 403:
        return HTTPException(403, inner_detail(response, "許可されていないアクセスです。"))
    if response.status_code == 404:
        return HTTPException(404, inner_detail(response, "対象が見つかりません。"))
    return HTTPException(503, "認証サービスが応答していません。")


async def require_user(request: Request) -> Identity:
    """Cookieをinner.pjの/api/auth/meへ転送し、実行者を特定する。"""
    response = await call_inner(request, "GET", "/api/auth/me")
    if response.status_code != 200:
        raise reject(response)
    body = response.json()
    return Identity(body["id"], body["login"], body["tenant_id"])
