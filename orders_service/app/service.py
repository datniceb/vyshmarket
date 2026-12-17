"""Бизнес-логика заказов."""
import json
import logging
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.broker import PAYMENT_TASKS
from app.db import transaction
from app.schemas import PaymentResult

logger = logging.getLogger("orders")

ORDER_FIELDS = "id, user_id, amount, description, status"


def create_order(user_id: str, amount: int, description: str) -> dict:
    order_id = uuid4()
    task = {
        "message_id": str(uuid4()),
        "order_id": str(order_id),
        "user_id": user_id,
        "amount": amount,
    }
    # Transactional Outbox, часть 1: заказ и задача на оплату сохраняются в одной транзакции
    with transaction() as conn:
        order = conn.execute(
            f"INSERT INTO orders (id, user_id, amount, description) VALUES (%s, %s, %s, %s) RETURNING {ORDER_FIELDS}",
            (order_id, user_id, amount, description),
        ).fetchone()
        conn.execute(
            "INSERT INTO outbox (queue, payload) VALUES (%s, %s)",
            (PAYMENT_TASKS, json.dumps(task)),
        )
    return order


def get_orders(user_id: str) -> list[dict]:
    with transaction() as conn:
        return conn.execute(
            f"SELECT {ORDER_FIELDS} FROM orders WHERE user_id = %s ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()


def get_order(user_id: str, order_id: UUID) -> dict | None:
    with transaction() as conn:
        return conn.execute(
            f"SELECT {ORDER_FIELDS} FROM orders WHERE id = %s AND user_id = %s",
            (order_id, user_id),
        ).fetchone()


def handle_payment_result(body: bytes):
    """Пришёл результат оплаты -> меняем статус заказа."""
    try:
        result = PaymentResult.model_validate_json(body)
    except ValidationError:
        logger.error("Непонятное сообщение, пропускаем: %r", body)
        return
    status = "FINISHED" if result.status == "SUCCESS" else "CANCELLED"

    # Статус меняется только из NEW, поэтому повторное сообщение ничего не испортит.
    # Из-за этого отдельный inbox здесь не нужен.
    with transaction() as conn:
        updated = conn.execute(
            "UPDATE orders SET status = %s WHERE id = %s AND status = 'NEW'",
            (status, result.order_id),
        ).rowcount
    if updated:
        logger.info("Заказ %s: %s %s", result.order_id, status, result.reason or "")
    else:
        logger.info("Заказ %s уже обработан или не найден, повтор пропущен", result.order_id)
