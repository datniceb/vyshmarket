"""API Gateway: только перенаправляет запросы в нужный сервис."""
import os

import httpx
from fastapi import FastAPI, HTTPException, Request, Response

# первая часть пути -> адрес сервиса
SERVICES = {
    "orders": os.getenv("ORDERS_URL", "http://orders-service:8000"),
    "accounts": os.getenv("PAYMENTS_URL", "http://payments-service:8000"),
}

app = FastAPI(title="ВышМаркет: API Gateway", docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/")
def index():
    return {
        "service": "ВышМаркет",
        "swagger": ["/orders/docs", "/accounts/docs"],
    }


@app.api_route("/{service}", methods=["GET", "POST"])
@app.api_route("/{service}/{path:path}", methods=["GET", "POST"])
async def proxy(service: str, request: Request):
    if service not in SERVICES:
        raise HTTPException(404, "Неизвестный маршрут")

    # Host у внутреннего сервиса свой, остальные заголовки передаём как есть
    headers = [(name, value) for name, value in request.headers.raw if name != b"host"]

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            answer = await client.request(
                request.method,
                SERVICES[service] + request.url.path,
                params=request.query_params,
                content=await request.body(),
                headers=headers,
            )
    except httpx.TimeoutException:
        raise HTTPException(504, "Сервис не ответил вовремя")
    except httpx.RequestError:
        raise HTTPException(502, "Сервис временно недоступен")

    return Response(
        content=answer.content,
        status_code=answer.status_code,
        media_type=answer.headers.get("content-type"),
    )
