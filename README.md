# ВышМаркет

Домашнее задание №4 по курсу «Конструирование программного обеспечения».

Маркетплейс из двух микросервисов: заказ создаётся сразу, а оплата проходит асинхронно через очередь сообщений. Даже если сообщение придёт несколько раз, деньги за заказ спишутся один раз.

**Стек:** Python 3.12, FastAPI, PostgreSQL, RabbitMQ, Docker Compose.

## Запуск

```bash
docker compose up --build
```

| Что | Адрес |
|---|---|
| API Gateway | http://localhost:8000 |
| Swagger заказов | http://localhost:8000/orders/docs |
| Swagger счетов | http://localhost:8000/accounts/docs |
| RabbitMQ (логин и пароль `market`) | http://localhost:15672 |

Остановить: `docker compose down`. Остановить и удалить данные: `docker compose down -v`.

## Архитектура

```mermaid
flowchart LR
    U[Пользователь] --> G[API Gateway]
    G --> O[Orders Service]
    G --> P[Payments Service]
    O --- ODB[(orders-db)]
    P --- PDB[(payments-db)]
    O -- payment_tasks --> Q{{RabbitMQ}}
    Q -- payment_tasks --> P
    P -- payment_results --> Q
    Q -- payment_results --> O
```

- **API Gateway** только перенаправляет запросы: `/orders...` в Orders Service, `/accounts...` в Payments Service.
- **Orders Service** создаёт заказы и показывает их статусы.
- **Payments Service** хранит счета и списывает деньги.

У каждого сервиса своя база. Напрямую сервисы друг друга не вызывают, они общаются только через RabbitMQ.

## API

В каждом запросе нужен заголовок `X-User-Id`. Все суммы передаются целым числом в копейках, чтобы не было ошибок округления.

| Метод | Путь | Что делает | Тело |
|---|---|---|---|
| POST | `/accounts` | создать счёт (у пользователя он один) | |
| POST | `/accounts/topup` | пополнить счёт | `{"amount": 100000}` |
| GET | `/accounts/balance` | посмотреть баланс | |
| POST | `/orders` | создать заказ и запустить оплату | `{"amount": 30000, "description": "Кружка ВШЭ"}` |
| GET | `/orders` | список своих заказов | |
| GET | `/orders/{id}` | статус заказа | |

Статусы заказа: `NEW` (только создан), `FINISHED` (оплачен), `CANCELLED` (оплата не прошла).

## Сценарий создания заказа

```mermaid
sequenceDiagram
    actor U as Пользователь
    participant O as Orders Service
    participant Q as RabbitMQ
    participant P as Payments Service

    U->>O: POST /orders
    Note over O: одна транзакция:<br/>заказ NEW + задача в outbox
    O-->>U: 201, статус NEW
    O->>Q: задача на оплату (из outbox)
    Q->>P: задача на оплату
    Note over P: сохранить в inbox
    P-->>Q: ack
    Note over P: одна транзакция:<br/>списание + отметка в inbox + результат в outbox
    P->>Q: SUCCESS или FAIL (из outbox)
    Q->>O: результат оплаты
    Note over O: NEW меняется на FINISHED или CANCELLED
    O-->>Q: ack
```

Оплата не проходит в двух случаях: у пользователя нет счёта (`NO_ACCOUNT`) или не хватает денег (`NOT_ENOUGH_MONEY`).

## Паттерны отказоустойчивости

### Transactional Outbox (оба сервиса)

Нельзя одной транзакцией записать данные в PostgreSQL и отправить сообщение в RabbitMQ. Если упасть между этими действиями, заказ будет создан, а оплата не начнётся.

Поэтому сообщение сначала сохраняется в таблицу `outbox` в той же транзакции, что и заказ. Отдельный поток читает таблицу, отправляет сообщение в RabbitMQ, ждёт подтверждения и только потом ставит `sent_at`.

### Transactional Inbox (Payments Service)

Сообщение из очереди сначала сохраняется в таблицу `inbox`, и только после этого отправляется `ack`. Если сервис упадёт раньше, RabbitMQ пришлёт сообщение ещё раз. Ключ таблицы `message_id`, поэтому дубль второй раз не запишется.

### Почему деньги списываются один раз

Доставка работает как at-least-once: сообщение не потеряется, но может прийти повторно. Эффект exactly-once получается за счёт идемпотентной обработки:

1. Дубль с тем же `message_id` отсекает таблица `inbox`.
2. Дубль с другим `message_id`, но с тем же заказом отсекает таблица `payments`, в ней ключ `order_id`.
3. Списание, отметка в `inbox` и результат в `outbox` сохраняются одной транзакцией. Если сервис упадёт посередине, откатится всё сразу.

### Параллельные операции с балансом

Проверка и списание выполняются одной атомарной командой (compare and swap):

```sql
UPDATE accounts SET balance = balance - :amount
WHERE user_id = :user_id AND balance >= :amount
```

Если команда не изменила ни одной строки, денег не хватило или счёта нет. Дополнительно в таблице стоит `CHECK (balance >= 0)`.

### Почему в Orders Service нет inbox

Статус меняется запросом с условием `WHERE status = 'NEW'`. Повторное сообщение уже ничего не изменит, операция идемпотентна сама по себе.

### Что будет при сбоях

| Сбой | Что произойдёт |
|---|---|
| Payments Service не работает | заказы создаются, задачи ждут в очереди и обработаются после запуска |
| RabbitMQ не работает | заказы создаются, сообщения копятся в `outbox` и уйдут позже |
| Сервис упал до `ack` | RabbitMQ доставит сообщение ещё раз |
| Сервис упал после отправки, но до `sent_at` | сообщение уйдёт повторно, получатель отбросит дубль |
| Сервис упал во время списания | транзакция откатится, задача останется в `inbox` и выполнится заново |
| В очередь попало сообщение с неправильным форматом | оно запишется в лог и будет пропущено |

## Проверка

**Postman:** импортировать `postman/vyshmarket.postman_collection.json` и нажать Run. Коллекция проходит все методы API и сама проверяет ответы.

**Автотесты** (система должна быть запущена):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r tests/requirements.txt
pytest tests
```

Тесты проверяют все сценарии, в том числе дубли сообщений и параллельные операции со счётом.

## Структура

```
api_gateway/        перенаправление запросов
orders_service/     заказы
payments_service/   счета и оплата
  app/main.py       HTTP-методы
  app/service.py    бизнес-логика
  app/db.py         таблицы и подключение к БД
  app/broker.py     работа с RabbitMQ
  app/workers.py    фоновые потоки (outbox, inbox, чтение очереди)
  app/schemas.py    форматы запросов, ответов и сообщений
postman/            коллекция Postman
tests/              автотесты
```
