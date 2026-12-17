"""Фоновые потоки сервиса."""
import logging
import threading
import time

from app import broker
from app.db import transaction
from app.service import process_next_task, save_payment_task

logger = logging.getLogger("payments")


def send_next_message(channel) -> bool:
    """Transactional Outbox, часть 2: взять одно сообщение из таблицы и отправить в очередь."""
    with transaction() as conn:
        # SKIP LOCKED: если запустить две копии сервиса, они не возьмут одну и ту же строку
        message = conn.execute(
            "SELECT id, queue, payload FROM outbox WHERE sent_at IS NULL "
            "ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED"
        ).fetchone()
        if message is None:
            return False
        broker.publish(channel, message["queue"], message["payload"])
        # Если упадём между publish и commit, сообщение уйдёт ещё раз (at-least-once)
        conn.execute("UPDATE outbox SET sent_at = now() WHERE id = %s", (message["id"],))
    return True


def outbox_worker():
    connection, channel = broker.open_channel()
    try:
        channel.confirm_delivery()  # ждём подтверждения от RabbitMQ
        while True:
            if not send_next_message(channel):
                connection.sleep(0.5)  # в отличие от time.sleep, не рвёт соединение с RabbitMQ
    finally:
        if connection.is_open:
            connection.close()


def tasks_worker():
    broker.consume(broker.PAYMENT_TASKS, save_payment_task)


def inbox_worker():
    while True:
        if not process_next_task():
            time.sleep(0.5)


def run_forever(worker):
    """Если упала БД или RabbitMQ, ждём и пробуем снова."""
    while True:
        try:
            worker()
        except Exception as error:
            logger.warning("%s: ошибка %r, повтор через 3 секунды", worker.__name__, error)
        time.sleep(3)


def start_workers():
    for worker in (tasks_worker, inbox_worker, outbox_worker):
        threading.Thread(target=run_forever, args=(worker,), daemon=True).start()
