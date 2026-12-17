"""Проверка всей системы через API Gateway. Перед запуском: docker compose up --build -d"""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
import requests

GATEWAY = os.getenv("GATEWAY_URL", "http://localhost:8000")
RABBIT = os.getenv("RABBIT_API_URL", "http://localhost:15672")


def api(method, path, user, **kwargs):
    return requests.request(method, GATEWAY + path, headers={"X-User-Id": user}, timeout=15, **kwargs)


def balance(user):
    return api("GET", "/accounts/balance", user).json()["balance"]


def create_order(user, amount):
    answer = api("POST", "/orders", user, json={"amount": amount, "description": "Кружка ВШЭ"})
    assert answer.status_code == 201
    assert answer.json()["status"] == "NEW"
    return answer.json()["id"]


def wait_status(user, order_id):
    """Оплата асинхронная, поэтому ждём, пока статус изменится."""
    for _ in range(100):
        status = api("GET", f"/orders/{order_id}", user).json()["status"]
        if status != "NEW":
            return status
        time.sleep(0.3)
    return "NEW"


def send_to_queue(queue, message):
    """Положить сообщение в очередь руками через веб-API RabbitMQ."""
    answer = requests.post(
        f"{RABBIT}/api/exchanges/%2F/amq.default/publish",
        auth=("market", "market"),
        json={
            "properties": {"delivery_mode": 2},
            "routing_key": queue,
            "payload": message if isinstance(message, str) else json.dumps(message),
            "payload_encoding": "string",
        },
        timeout=10,
    )
    assert answer.json() == {"routed": True}


@pytest.fixture
def user():
    """Новый пользователь без счёта."""
    return f"user-{uuid4()}"


@pytest.fixture
def rich_user(user):
    """Пользователь, у которого на счёте 1000."""
    assert api("POST", "/accounts", user).status_code == 201
    assert api("POST", "/accounts/topup", user, json={"amount": 1000}).status_code == 200
    return user


def test_account(user):
    assert api("GET", "/accounts/balance", user).status_code == 404
    assert api("POST", "/accounts/topup", user, json={"amount": 100}).status_code == 404
    assert api("POST", "/accounts", user).json() == {"user_id": user, "balance": 0}
    assert api("POST", "/accounts", user).status_code == 409
    assert api("POST", "/accounts/topup", user, json={"amount": 100}).json()["balance"] == 100
    assert balance(user) == 100


@pytest.mark.parametrize("amount", [0, -5, 1.5, "100", True, None])
def test_wrong_amount(rich_user, amount):
    assert api("POST", "/accounts/topup", rich_user, json={"amount": amount}).status_code == 422
    body = {"amount": amount, "description": "x"}
    assert api("POST", "/orders", rich_user, json=body).status_code == 422
    assert balance(rich_user) == 1000


def test_request_without_user_id():
    assert requests.get(GATEWAY + "/orders", timeout=10).status_code == 422


def test_order_paid(rich_user):
    order_id = create_order(rich_user, 300)
    assert wait_status(rich_user, order_id) == "FINISHED"
    assert balance(rich_user) == 700


def test_not_enough_money(rich_user):
    order_id = create_order(rich_user, 1001)
    assert wait_status(rich_user, order_id) == "CANCELLED"
    assert balance(rich_user) == 1000


def test_no_account(user):
    assert wait_status(user, create_order(user, 100)) == "CANCELLED"


def test_order_list_and_foreign_order(rich_user):
    first, second = create_order(rich_user, 10), create_order(rich_user, 20)
    orders = api("GET", "/orders", rich_user).json()
    assert [order["id"] for order in orders] == [second, first]
    assert api("GET", f"/orders/{first}", "someone-else").status_code == 404


def test_duplicates_charge_once(rich_user):
    """Одно и то же событие пришло много раз -- деньги списались один раз."""
    order_id = str(uuid4())
    task = {"message_id": str(uuid4()), "order_id": order_id, "user_id": rich_user, "amount": 300}
    for _ in range(5):
        send_to_queue("payment_tasks", task)
    # тот же заказ, но message_id другой
    for _ in range(5):
        send_to_queue("payment_tasks", {**task, "message_id": str(uuid4())})
    # заказ, созданный позже, обработается после дублей
    assert wait_status(rich_user, create_order(rich_user, 100)) == "FINISHED"
    time.sleep(2)
    assert balance(rich_user) == 600


def test_repeated_result_does_not_change_status(rich_user):
    order_id = create_order(rich_user, 100)
    assert wait_status(rich_user, order_id) == "FINISHED"
    send_to_queue("payment_results", {"message_id": str(uuid4()), "order_id": order_id, "status": "FAIL"})
    time.sleep(2)
    assert wait_status(rich_user, order_id) == "FINISHED"


def test_broken_message_does_not_stop_service(rich_user):
    huge = json.dumps(
        {"message_id": str(uuid4()), "order_id": str(uuid4()), "user_id": rich_user, "amount": 10**30}
    )
    for queue in ("payment_tasks", "payment_results"):
        for message in ("не json", "[]", "{}", '{"order_id": 1, "message_id": 2}', huge):
            send_to_queue(queue, message)
    assert wait_status(rich_user, create_order(rich_user, 100)) == "FINISHED"


def test_parallel_operations(rich_user):
    """1000 на счёте + 10 пополнений по 100, одновременно 30 заказов по 100."""
    with ThreadPoolExecutor(20) as pool:
        top_ups = [
            pool.submit(api, "POST", "/accounts/topup", rich_user, json={"amount": 100}) for _ in range(10)
        ]
        orders = [pool.submit(create_order, rich_user, 100) for _ in range(30)]
        assert all(t.result().status_code == 200 for t in top_ups)
        statuses = [wait_status(rich_user, o.result()) for o in orders]
    paid = statuses.count("FINISHED")
    assert paid + statuses.count("CANCELLED") == 30
    assert balance(rich_user) == 2000 - paid * 100
    assert balance(rich_user) >= 0
