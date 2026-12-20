"""outer.pjが使うPostgreSQLへの接続と、起動時のテーブル用意。"""

import os

from fastapi import Request
from psycopg_pool import AsyncConnectionPool


# 起動のたびに流す定義。既にあれば何もしない。
SCHEMA = """
CREATE TABLE IF NOT EXISTS app_users (
    user_id text PRIMARY KEY,
    tenant_id text NOT NULL,
    entra_oid text UNIQUE,
    external_user_ref text,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS pins (
    id uuid PRIMARY KEY,
    tenant_id text NOT NULL,
    area_id text NOT NULL,
    user_id text NOT NULL,
    text text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS pins_area_idx ON pins (tenant_id, area_id, created_at DESC);

CREATE TABLE IF NOT EXISTS sso_events (
    id uuid PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    event text NOT NULL,
    tenant_id text NOT NULL,
    entra_oid text NOT NULL,
    user_id text
);
CREATE INDEX IF NOT EXISTS sso_events_time_idx ON sso_events (occurred_at DESC);
"""


def create_pool() -> AsyncConnectionPool:
    """接続プールを作る。開くのは起動時で、ここでは接続しない。"""
    return AsyncConnectionPool(
        os.environ.get("DATABASE_URL", "postgresql://outer:outer@postgres:5432/outer"),
        min_size=1, max_size=4, timeout=5, open=False,
    )


async def prepare(pool: AsyncConnectionPool):
    """接続を確かめ、テーブルと索引を用意する。"""
    async with pool.connection() as connection:
        await connection.execute(SCHEMA)


def pool(request: Request) -> AsyncConnectionPool:
    """起動時に用意した接続プールをリクエストから取り出す依存関数。"""
    return request.app.state.pool
