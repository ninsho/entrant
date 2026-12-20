"""outer.pjが持つpin（領域への目印）。本体はinner.pjの領域で、outer.pjは付随情報だけを持つ。"""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field, field_validator

from .database import pool
from .identity import Identity, call_inner, reject, require_user


class PinInput(BaseModel):
    """pinの作成で受け取る入力。"""

    #: pinの本文。
    text: str = Field(min_length=1, max_length=200)

    @field_validator("text", mode="before")
    @classmethod
    def trim_text(cls, value):
        """本文の前後の空白を取り除く。文字列以外はそのまま通す。"""
        return value.strip() if isinstance(value, str) else value


router = APIRouter(tags=["pin"])
Pool = Annotated[AsyncConnectionPool, Depends(pool)]
CurrentUser = Annotated[Identity, Depends(require_user)]
PinId = Annotated[UUID, Path()]
AreaId = Annotated[str, Path(min_length=1, max_length=64)]


def pin_response(row: dict) -> dict:
    """1件のpinを応答用の形に整える。"""
    return {
        "id": str(row["id"]), "tenant_id": row["tenant_id"], "area_id": row["area_id"],
        "user_id": row["user_id"], "text": row["text"],
        "created_at": row["created_at"].astimezone(UTC).isoformat(),
    }


async def remember_user(connection, identity: Identity):
    """実行者を対応表へ記録する。移植時に識別子を差し替えるための受け皿。

    本来はSSOログインの時点で記録する。SSOを作るまでは、書き込みのたびに補う。
    """
    await connection.execute(
        """
        INSERT INTO app_users (user_id, tenant_id) VALUES (%s, %s)
        ON CONFLICT (user_id) DO UPDATE
            SET tenant_id = EXCLUDED.tenant_id, last_seen_at = now()
        """,
        (identity.user_id, identity.tenant_id),
    )


@router.post("/api/areas/{area_id}/pins", status_code=201)
async def create_pin(
    area_id: AreaId, body: PinInput, request: Request, identity: CurrentUser, connections: Pool,
):
    """領域にpinを刺す。領域の実在と可視性はinner.pjに確認し、所有者は実行者から決める。"""
    found = await call_inner(request, "GET", f"/api/areas/{area_id}")
    if found.status_code != 200:
        raise reject(found)
    pin = {
        "id": uuid4(), "tenant_id": identity.tenant_id, "area_id": area_id,
        "user_id": identity.user_id, "text": body.text, "created_at": datetime.now(UTC),
    }
    async with connections.connection() as connection:
        await remember_user(connection, identity)
        await connection.execute(
            "INSERT INTO pins (id, tenant_id, area_id, user_id, text, created_at)"
            " VALUES (%(id)s, %(tenant_id)s, %(area_id)s, %(user_id)s, %(text)s, %(created_at)s)",
            pin,
        )
    return pin_response(pin)


@router.delete("/api/pins/{pin_id}", status_code=204)
async def delete_pin(pin_id: PinId, identity: CurrentUser, connections: Pool):
    """自分が刺したpinだけを削除する。同じテナントの他人のpinは403、別テナントは404。"""
    async with connections.connection() as connection:
        connection.row_factory = dict_row
        found = await connection.execute(
            "SELECT user_id FROM pins WHERE id = %s AND tenant_id = %s",
            (pin_id, identity.tenant_id),
        )
        pin = await found.fetchone()
        if pin is None:
            raise HTTPException(404, "pinが見つかりません。")
        if pin["user_id"] != identity.user_id:
            raise HTTPException(403, "自分が刺したpinだけを削除できます。")
        await connection.execute("DELETE FROM pins WHERE id = %s", (pin_id,))


@router.get("/api/areas-with-pins")
async def list_areas_with_pins(
    request: Request, connections: Pool,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """inner.pjの領域に、outer.pjのpinを合わせて返す。

    領域の取得が200なら実行者の資格もそこで確認できているため、/api/auth/meは呼ばない。
    """
    areas = await call_inner(request, "GET", f"/api/areas?limit={limit}&offset={offset}")
    if areas.status_code != 200:
        raise reject(areas)
    page = areas.json()
    items = page["items"]
    pins: dict[str, list[dict]] = {}
    if items:
        async with connections.connection() as connection:
            connection.row_factory = dict_row
            found = await connection.execute(
                "SELECT * FROM pins WHERE tenant_id = %s AND area_id = ANY(%s)"
                " ORDER BY created_at DESC, id DESC",
                (items[0]["tenant_id"], [item["id"] for item in items]),
            )
            for row in await found.fetchall():
                pins.setdefault(row["area_id"], []).append(pin_response(row))
    return {
        "items": [{**item, "pins": pins.get(item["id"], [])} for item in items],
        "has_more": page["has_more"],
    }
