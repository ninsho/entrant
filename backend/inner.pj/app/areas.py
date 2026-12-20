"""テナントとユーザーの2軸を持つ領域リソース。読みはテナント単位、書き換えは本人単位。"""

from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from .database import Resources
from .models import AreaInfo, AreaInput, AreaPage
from .security import Identity, require_identity, resources


router = APIRouter(prefix="/api/areas", tags=["領域"])
Store = Annotated[Resources, Depends(resources)]
CurrentUser = Annotated[Identity, Depends(require_identity)]
AreaId = Annotated[str, Path(min_length=1, max_length=64)]


def stored_now() -> datetime:
    """MongoDBの保存精度に合わせ、現在時刻をミリ秒へ丸める。作成応答と取得応答を一致させるため。"""
    now = datetime.now(UTC)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


def area_info(area: dict, logins: dict[str, str]) -> AreaInfo:
    """領域の文書と、ユーザーIDからログイン名への対応表から応答を組み立てる。"""
    return AreaInfo(
        id=area["_id"], tenant_id=area["tenant_id"], user_id=area["user_id"],
        user_login=logins.get(area["user_id"], "(不明)"),
        name=area["name"], created_at=area["created_at"],
    )


@router.post("", status_code=201, response_model=AreaInfo)
def create_area(body: AreaInput, identity: CurrentUser, store: Store):
    """領域を作成する。所属テナントと作成者は実行者から決め、入力では受け取らない。"""
    area = {
        "_id": str(uuid4()), "tenant_id": identity.tenant_id,
        "user_id": identity.user["_id"], "name": body.name,
        "created_at": stored_now(),
    }
    store.db.areas.insert_one(area)
    return area_info(area, {identity.user["_id"]: identity.user["login"]})


@router.get("", response_model=AreaPage)
def list_areas(
    identity: CurrentUser, store: Store,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """同じテナントの領域を新しい順に返す。作成者が誰かは応答で示す。limit+1件読み、続きの有無を判定する。"""
    areas = list(store.db.areas.find({"tenant_id": identity.tenant_id})
                 .sort([("created_at", -1), ("_id", -1)]).skip(offset).limit(limit + 1))
    items = areas[:limit]
    logins = {
        user["_id"]: user["login"]
        for user in store.db.users.find({"_id": {"$in": [area["user_id"] for area in items]}})
    }
    return AreaPage(
        items=[area_info(area, logins) for area in items],
        has_more=len(areas) > limit,
    )


@router.get("/{area_id}", response_model=AreaInfo)
def get_area(area_id: AreaId, identity: CurrentUser, store: Store):
    """領域を1件返す。同じテナントなら他人の領域も見え、別テナントは存在を伏せて404。"""
    area = store.db.areas.find_one({"_id": area_id, "tenant_id": identity.tenant_id})
    if area is None:
        raise HTTPException(404, "領域が見つかりません。")
    owner = store.db.users.find_one({"_id": area["user_id"]})
    return area_info(area, {area["user_id"]: owner["login"]} if owner else {})


@router.delete("/{area_id}", status_code=204)
def delete_area(area_id: AreaId, identity: CurrentUser, store: Store):
    """自分が作った領域だけを削除する。同じテナントの他人の領域は403、別テナントは存在を伏せて404。"""
    area = store.db.areas.find_one({"_id": area_id, "tenant_id": identity.tenant_id})
    if area is None:
        raise HTTPException(404, "領域が見つかりません。")
    if area["user_id"] != identity.user["_id"]:
        raise HTTPException(403, "自分が作成した領域だけを削除できます。")
    store.db.areas.delete_one({"_id": area_id})
