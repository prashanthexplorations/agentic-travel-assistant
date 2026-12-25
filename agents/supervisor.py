from langchain_core.messages import SystemMessage
from core.llm_factory import get_structured_llm
from core.state import AMAState, RouterDecision

def supervisor_node(state: AMAState) -> dict:
    router = get_structured_llm(RouterDecision)
    prompt = (
        "You are the Supervisor for a Travel & Leisure Concierge assistant.\n"
        "Select ALL specialist agents needed to answer the user's request in a single plan:\n"
        "- leisure: itineraries, sightseeing, activities, multi-modal transport search (flights, trains, buses, road), "
        "mock transport bookings (flight/train/bus/taxi), and viewing saved bookings\n"
        "- hospitality: hotels, stays, dining, and mock hotel bookings\n"
        "- finance: trip budget estimates and cost breakdowns\n"
        "Return an empty list only if no specialist tools are needed."
    )
    decision: RouterDecision = router.invoke([SystemMessage(content=prompt)] + state["messages"])

    trace = list(state.get("trace", [])) + [
        {
            "node": "supervisor",
            "provider": "router (Azure -> Gemini fallback)",
            "detail": f"plan -> {decision.agents_to_call} | {decision.reasoning}",
        }
    ]
    return {"agents_to_call": decision.agents_to_call, "trace": trace}