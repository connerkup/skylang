"""Deterministic executable model used to test generated transaction semantics.

This is not a production database implementation.  Its single lock models the
serialization point supplied by PostgreSQL's idempotency row and product lock.
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Dict

from skylang.loom.semantics.numeric import to_minor_units


@dataclass(frozen=True)
class ExecutionResult:
    status: int
    body: dict


class CheckoutReferenceExecutor:
    # Quantity ceiling mirrors the contract guard that bounds price * quantity
    # inside the Currency domain.
    QUANTITY_CEILING = 1000

    def __init__(self, product_id: str, price: Decimal, stock: int):
        self.product_id = product_id
        # Money is held in minor units so that arithmetic is exact and matches
        # both the proof model and the emitted TypeScript.
        self.price = to_minor_units(price)
        self.stock = stock
        self.orders: list[dict] = []
        self.outbox: list[dict] = []
        self._executions: Dict[str, tuple[str, ExecutionResult]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _hash(payload: dict) -> str:
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _event_id(request_id: str) -> str:
        digest = hashlib.sha256(
            f"language-x:{request_id}:OrderFulfillmentQueue".encode()
        ).hexdigest()
        return str(uuid.UUID(digest[:32], version=5))

    def checkout(
        self,
        *,
        request_id: str,
        product_id: str,
        quantity: int,
        customer_email: str,
    ) -> ExecutionResult:
        payload = {
            "requestId": request_id,
            "productId": product_id,
            "quantity": quantity,
            "customerEmail": customer_email,
        }
        request_hash = self._hash(payload)
        with self._lock:
            prior = self._executions.get(request_id)
            if prior:
                if prior[0] != request_hash:
                    return ExecutionResult(409, {"error": "IDEMPOTENCY_KEY_REUSED"})
                return prior[1]
            if quantity <= 0:
                return ExecutionResult(400, {"error": "INVALID_QUANTITY"})
            if quantity > self.QUANTITY_CEILING:
                return ExecutionResult(400, {"error": "QUANTITY_TOO_LARGE"})
            if product_id != self.product_id:
                return ExecutionResult(404, {"error": "PRODUCT_NOT_FOUND"})
            if self.stock < quantity:
                return ExecutionResult(400, {"error": "INSUFFICIENT_STOCK"})

            self.stock -= quantity
            order = {
                "id": str(uuid.uuid5(uuid.NAMESPACE_URL, request_id)),
                "customerEmail": customer_email,
                "totalAmount": self.price * quantity,
                "status": "Pending",
            }
            event_id = self._event_id(request_id)
            result = ExecutionResult(200, order)
            self.orders.append(order)
            self.outbox.append(
                {
                    "eventId": event_id,
                    "effect": "OrderFulfillmentQueue",
                    "payload": order,
                }
            )
            self._executions[request_id] = (request_hash, result)
            return result
