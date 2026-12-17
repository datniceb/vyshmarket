import logging
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException

from app import service
from app.db import init_db
from app.schemas import Account, TopUp
from app.workers import start_workers

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("pika").setLevel(logging.CRITICAL)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    start_workers()
    yield


app = FastAPI(
    title="ВышМаркет: Payments Service",
    lifespan=lifespan,
    docs_url="/accounts/docs",
    openapi_url="/accounts/openapi.json",
    redoc_url=None,
    redirect_slashes=False,
)

UserId = Annotated[str, Header(alias="X-User-Id", min_length=1, max_length=100)]


@app.post("/accounts", response_model=Account, status_code=201, summary="Создать счёт")
def create_account(user_id: UserId):
    account = service.create_account(user_id)
    if account is None:
        raise HTTPException(409, "У пользователя уже есть счёт")
    return account


@app.post("/accounts/topup", response_model=Account, summary="Пополнить счёт")
def top_up(data: TopUp, user_id: UserId):
    account = service.top_up(user_id, data.amount)
    if account is None:
        raise HTTPException(404, "Счёт не найден")
    return account


@app.get("/accounts/balance", response_model=Account, summary="Посмотреть баланс")
def get_balance(user_id: UserId):
    account = service.get_account(user_id)
    if account is None:
        raise HTTPException(404, "Счёт не найден")
    return account
