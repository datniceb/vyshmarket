from enum import Enum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class OrderStatus(str, Enum):
    NEW = "NEW"
    FINISHED = "FINISHED"
    CANCELLED = "CANCELLED"


class OrderCreate(BaseModel):
    amount: int = Field(gt=0, le=10**12, strict=True, description="Сумма заказа в копейках", examples=[30000])
    # символ с кодом 0 PostgreSQL в TEXT не сохраняет, поэтому сразу его запрещаем
    description: str = Field(min_length=1, max_length=500, pattern=r"^[^\x00]*$", examples=["Кружка ВШЭ"])


class Order(BaseModel):
    id: UUID
    user_id: str
    amount: int
    description: str
    status: OrderStatus


class PaymentResult(BaseModel):
    """Сообщение из очереди payment_results."""
    order_id: UUID
    status: Literal["SUCCESS", "FAIL"]
    reason: str | None = None
