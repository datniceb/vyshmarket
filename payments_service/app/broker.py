"""Работа с RabbitMQ."""
import os

import pika

RABBIT_URL = os.getenv("RABBIT_URL", "amqp://market:market@rabbitmq:5672/")

PAYMENT_TASKS = "payment_tasks"      # Orders -> Payments: "оплати заказ"
PAYMENT_RESULTS = "payment_results"  # Payments -> Orders: "оплата прошла / не прошла"


def open_channel():
    connection = pika.BlockingConnection(pika.URLParameters(RABBIT_URL))
    channel = connection.channel()
    # durable: очередь переживает перезапуск RabbitMQ
    channel.queue_declare(queue=PAYMENT_TASKS, durable=True)
    channel.queue_declare(queue=PAYMENT_RESULTS, durable=True)
    return connection, channel


def publish(channel, queue: str, body: str):
    """Отправить сообщение. Если брокер его не принял, будет исключение."""
    channel.basic_publish(
        exchange="",
        routing_key=queue,
        body=body.encode(),
        properties=pika.BasicProperties(
            content_type="application/json",
            delivery_mode=2,  # сообщение сохраняется на диск
        ),
        mandatory=True,
    )


def consume(queue: str, handler):
    """Читать очередь. ack отправляем только после того, как handler всё сохранил в БД."""
    connection, channel = open_channel()
    try:
        channel.basic_qos(prefetch_count=10)
        for method, _, body in channel.consume(queue):
            handler(body)
            channel.basic_ack(method.delivery_tag)
    finally:
        if connection.is_open:
            connection.close()
