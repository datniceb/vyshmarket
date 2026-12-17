import os

import psycopg
from psycopg.rows import dict_row

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://market:market@payments-db:5432/payments")

SCHEMA = """
-- user_id -- первичный ключ, поэтому у пользователя не больше одного счёта
CREATE TABLE IF NOT EXISTS accounts (
    user_id TEXT PRIMARY KEY,
    balance BIGINT NOT NULL DEFAULT 0 CHECK (balance >= 0)
);

-- order_id -- первичный ключ, поэтому за один заказ не больше одной оплаты
CREATE TABLE IF NOT EXISTS payments (
    order_id   UUID PRIMARY KEY,
    user_id    TEXT NOT NULL,
    amount     BIGINT NOT NULL CHECK (amount > 0),
    status     TEXT NOT NULL CHECK (status IN ('PROCESSING', 'SUCCESS', 'FAIL')),
    reason     TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- задачи на оплату, которые пришли из RabbitMQ
CREATE TABLE IF NOT EXISTS inbox (
    message_id   UUID PRIMARY KEY,
    order_id     UUID NOT NULL,
    user_id      TEXT NOT NULL,
    amount       BIGINT NOT NULL CHECK (amount > 0),
    received_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    processed_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS inbox_new_idx ON inbox (received_at) WHERE processed_at IS NULL;

-- результаты оплаты, которые нужно отправить в RabbitMQ
CREATE TABLE IF NOT EXISTS outbox (
    id         BIGSERIAL PRIMARY KEY,
    queue      TEXT NOT NULL,
    payload    TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at    TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS outbox_unsent_idx ON outbox (id) WHERE sent_at IS NULL;
"""


def transaction():
    """with transaction() as conn: ... -- commit в конце блока, rollback при ошибке."""
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


def init_db():
    with transaction() as conn:
        conn.execute(SCHEMA)
