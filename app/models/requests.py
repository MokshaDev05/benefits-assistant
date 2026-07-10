"""API request models."""
from __future__ import annotations

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000, description="The employee's question.")
    thread_id: str = Field(
        default="default",
        max_length=128,
        description="Conversation thread ID for short-term memory. Optional.",
    )
