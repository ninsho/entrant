from dataclasses import dataclass

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database
from redis import Redis

from .config import Settings


@dataclass
class Resources:
    """アプリが使う設定と外部接続をまとめて持ち回るための入れ物。"""

    #: 読み込み済みの設定値。
    settings: Settings
    #: MongoDBのクライアント。終了時に閉じる。
    mongo: MongoClient
    #: 実際に読み書きするデータベース。
    db: Database
    #: 失効トークン管理に使うRedis接続。
    redis: Redis


def connect(settings: Settings) -> Resources:
    """MongoDBとRedisへ接続し、索引を用意してResourcesを返す。失敗時は接続を閉じる。"""
    mongo = MongoClient(settings.mongo_url, tz_aware=True, serverSelectionTimeoutMS=3000)
    redis = Redis.from_url(
        settings.redis_url, decode_responses=True,
        socket_connect_timeout=2, socket_timeout=2,
    )
    try:
        mongo.admin.command("ping")
        redis.ping()
        db = mongo[settings.mongo_database]
        db.users.create_index("login", unique=True)
        db.users.create_index(
            [("tenant_id", ASCENDING), ("external_id", ASCENDING)],
            unique=True, partialFilterExpression={"external_id": {"$exists": True}},
        )
        db.users.create_index("tenant_id")
        db.auth_events.create_index([
            ("user_id", ASCENDING), ("occurred_at", DESCENDING), ("_id", DESCENDING),
        ])
        db.areas.create_index([
            ("tenant_id", ASCENDING), ("created_at", DESCENDING), ("_id", DESCENDING),
        ])
        return Resources(settings, mongo, db, redis)
    except Exception:
        mongo.close()
        redis.close()
        raise
