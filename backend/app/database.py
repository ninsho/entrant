from dataclasses import dataclass

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database
from redis import Redis

from .config import Settings


@dataclass
class Resources:
    settings: Settings
    mongo: MongoClient
    db: Database
    redis: Redis


def connect(settings: Settings) -> Resources:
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
        db.auth_events.create_index([
            ("user_id", ASCENDING), ("occurred_at", DESCENDING), ("_id", DESCENDING),
        ])
        return Resources(settings, mongo, db, redis)
    except Exception:
        mongo.close()
        redis.close()
        raise
