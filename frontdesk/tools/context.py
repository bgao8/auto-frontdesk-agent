from dataclasses import dataclass


@dataclass(frozen=True)
class ToolContext:
    """Who is asking. Set by our code from the authenticated request, never by the model."""

    shop_id: int
    customer_id: int
    turn_id: int | None = None
