"""Бизнес-логика счетов и оплаты."""
import json
import logging
from uuid import uuid4

from pydantic import ValidationError

from app.broker import PAYMENT_RESULTS
from app.db import transaction
from app.schemas import PaymentTask

logger = logging.getLogger("payments")


# ---------- счета ----------

def create_account(user_id: str) -> dict | None:
    """Вернёт None, если счёт уже есть."""
    with transaction() as conn:
        return conn.execute(
            "INSERT INTO accounts (user_id) VALUES (%s) ON CONFLICT DO NOTHING RETURNING user_id, balance",
            (user_id,),
        ).fetchone()


def top_up(user_id: str, amount: int) -> dict | None:
    """Вернёт None, если счёта нет."""
    with transaction() as conn:
        return conn.execute(
            "UPDATE accounts SET balance = balance + %s WHERE user_id = %s RETURNING user_id, balance",
            (amount, user_id),
        ).fetchone()


def get_account(user_id: str) -> dict | None:
    with transaction() as conn:
        return conn.execute(
            "SELECT user_id, balance FROM accounts WHERE user_id = %s",
            (user_id,),
        ).fetchone()


# ---------- оплата заказа ----------

def save_payment_task(body: bytes):
    """Transactional Inbox, часть 1: сохранить задачу из очереди в БД."""
    try:
        task = PaymentTask.model_validate_json(body)
    except ValidationError:
        logger.error("Непонятное сообщение, пропускаем: %r", body)
        return

    with transaction() as conn:
        saved = conn.execute(
            "INSERT INTO inbox (message_id, order_id, user_id, amount) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (message_id) DO NOTHING",
            (task.message_id, task.order_id, task.user_id, task.amount),
        ).rowcount
    if not saved:
        logger.info("Дубль сообщения %s пропущен", task.message_id)


def charge(conn, user_id: str, amount: int) -> tuple[str, str | None]:
    """Списать деньги. Возвращает статус оплаты и причину отказа."""
    # Проверка баланса и списание -- одна атомарная команда (compare and swap),
    # поэтому параллельные операции не уведут баланс в минус и не потеряют изменения
    charged = conn.execute(
        "UPDATE accounts SET balance = balance - %s WHERE user_id = %s AND balance >= %s",
        (amount, user_id, amount),
    ).rowcount
    if charged:
        return "SUCCESS", None

    account = conn.execute("SELECT 1 AS found FROM accounts WHERE user_id = %s", (user_id,)).fetchone()
    return "FAIL", "NOT_ENOUGH_MONEY" if account else "NO_ACCOUNT"


def process_next_task() -> bool:
    """Transactional Inbox, часть 2 + Transactional Outbox, часть 1.

    Списание, отметка в inbox и запись результата в outbox идут в одной транзакции:
    либо сохранится всё, либо ничего.
    """
    with transaction() as conn:
        task = conn.execute(
            "SELECT message_id, order_id, user_id, amount FROM inbox WHERE processed_at IS NULL "
            "ORDER BY received_at LIMIT 1 FOR UPDATE SKIP LOCKED"
        ).fetchone()
        if task is None:
            return False

        # Вторая защита от двойного списания: по самому заказу, даже если message_id другой
        is_new = conn.execute(
            "INSERT INTO payments (order_id, user_id, amount, status) VALUES (%s, %s, %s, 'PROCESSING') "
            "ON CONFLICT (order_id) DO NOTHING",
            (task["order_id"], task["user_id"], task["amount"]),
        ).rowcount

        if is_new:
            status, reason = charge(conn, task["user_id"], task["amount"])
            conn.execute(
                "UPDATE payments SET status = %s, reason = %s WHERE order_id = %s",
                (status, reason, task["order_id"]),
            )
            result = {
                "message_id": str(uuid4()),
                "order_id": str(task["order_id"]),
                "status": status,
                "reason": reason,
            }
            conn.execute(
                "INSERT INTO outbox (queue, payload) VALUES (%s, %s)",
                (PAYMENT_RESULTS, json.dumps(result)),
            )
            logger.info("Оплата заказа %s: %s %s", task["order_id"], status, reason or "")
        else:
            logger.info("Заказ %s уже оплачивали, повтор пропущен", task["order_id"])

        conn.execute("UPDATE inbox SET processed_at = now() WHERE message_id = %s", (task["message_id"],))
    return True
