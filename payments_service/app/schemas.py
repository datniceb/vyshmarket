from uuid import UUID

from pydantic import BaseModel, Field


class TopUp(BaseModel):
    amount: int = Field(gt=0, le=10**12, strict=True, description="Сумма пополнения в копейках", examples=[100000])


class Account(BaseModel):
    user_id: str
    balance: int = Field(description="Баланс в копейках")


class PaymentTask(BaseModel):
    """Сообщение из очереди payment_tasks."""
    message_id: UUID
    order_id: UUID
    user_id: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00]*$")
    amount: int = Field(gt=0, le=10**12, strict=True)
