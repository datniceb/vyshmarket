import logging
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException

from app import service
from app.db import init_db
from app.schemas import Order, OrderCreate
from app.workers import start_workers

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("pika").setLevel(logging.CRITICAL)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    start_workers()
    yield


app = FastAPI(
    title="ВышМаркет: Orders Service",
    lifespan=lifespan,
    docs_url="/orders/docs",
    openapi_url="/orders/openapi.json",
    redoc_url=None,
    redirect_slashes=False,
)

UserId = Annotated[str, Header(alias="X-User-Id", min_length=1, max_length=100)]


@app.post("/orders", response_model=Order, status_code=201, summary="Создать заказ")
def create_order(data: OrderCreate, user_id: UserId):
    return service.create_order(user_id, data.amount, data.description)


@app.get("/orders", response_model=list[Order], summary="Список заказов пользователя")
def get_orders(user_id: UserId):
    return service.get_orders(user_id)


@app.get("/orders/{order_id}", response_model=Order, summary="Статус заказа")
def get_order(order_id: UUID, user_id: UserId):
    order = service.get_order(user_id, order_id)
    if order is None:
        raise HTTPException(404, "Заказ не найден")
    return order
