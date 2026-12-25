import operator
from typing import Annotated, Literal, TypedDict
from langchain_core.messages import BaseMessage
from pydantic import BaseModel, Field
from langgraph.graph.message import add_messages


def _merge_dicts(left: dict[str, str] | None, right: dict[str, str] | None) -> dict[str, str]:
    merged = dict(left or {})
    merged.update(right or {})
    return merged


class RouterDecision(BaseModel):
    agents_to_call: list[Literal["finance", "leisure", "hospitality"]] = Field(
        description="All specialist agents needed to answer the user's request (empty list if a direct reply is enough)."
    )
    reasoning: str = Field(description="Brief explanation for this routing plan.")


class TraceEvent(TypedDict):
    node: str
    provider: str
    detail: str


class AMAState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    agents_to_call: list[str]
    domain_notes: Annotated[dict[str, str], _merge_dicts]
    pending_bookings: Annotated[list[dict], operator.add]   # Queued mutations awaiting human approval
    trace: Annotated[list[dict], operator.add]
    step_count: int