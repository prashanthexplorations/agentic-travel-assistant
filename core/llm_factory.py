from typing import Literal
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import AzureChatOpenAI
from core.config import settings


def _build_models(timeout: int = 30, max_tokens: int | None = None):
    azure = AzureChatOpenAI(
        azure_deployment=settings.AZURE_OPENAI_DEPLOYMENT,
        api_version=settings.AZURE_OPENAI_API_VERSION,
        azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
        api_key=settings.AZURE_OPENAI_API_KEY,
        use_responses_api=True,
        reasoning={"effort": "low"},
        max_retries=0,  # fail over immediately on timeout/error
        timeout=timeout,
        max_tokens=max_tokens,
    )
    gemini = ChatGoogleGenerativeAI(
        model=settings.GEMINI_MODEL,
        google_api_key=settings.GOOGLE_API_KEY,
        max_retries=0,
        timeout=timeout,
        max_output_tokens=max_tokens,
    )
    return azure, gemini


def _build_fast_models(timeout: int = 30, max_tokens: int | None = None):
    azure = AzureChatOpenAI(
        azure_deployment=settings.AZURE_OPENAI_DEPLOYMENT,
        api_version=settings.AZURE_OPENAI_API_VERSION,
        azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
        api_key=settings.AZURE_OPENAI_API_KEY,
        max_retries=0,
        timeout=timeout,
        max_tokens=max_tokens,
    )
    gemini = ChatGoogleGenerativeAI(
        model=settings.GEMINI_MODEL,
        google_api_key=settings.GOOGLE_API_KEY,
        max_retries=0,
        timeout=timeout,
        max_output_tokens=max_tokens,
    )
    return azure, gemini


def _order_models(azure, gemini, prefer: Literal["azure", "gemini"] = "azure"):
    return (gemini, azure) if prefer == "gemini" else (azure, gemini)


def get_llm(prefer: Literal["azure", "gemini"] = "azure", timeout: int = 45):
    azure, gemini = _build_fast_models(timeout=timeout)
    primary, fallback = _order_models(azure, gemini, prefer)
    return primary.with_fallbacks([fallback], exceptions_to_handle=(Exception,))


def get_structured_llm(
    schema,
    prefer: Literal["azure", "gemini"] = "azure",
    timeout: int = 25,
):
    azure, gemini = _build_fast_models(timeout=timeout)
    primary, fallback = _order_models(azure, gemini, prefer)
    return primary.with_structured_output(schema).with_fallbacks(
        [fallback.with_structured_output(schema)],
        exceptions_to_handle=(Exception,),
    )


def get_tool_llm(
    tools: list,
    prefer: Literal["azure", "gemini"] = "azure",
    timeout: int = 30,
    max_tokens: int = 600,
):
    # Use _build_models() so AzureChatOpenAI uses the Responses API for tool calling + reasoning
    azure, gemini = _build_models(timeout=timeout, max_tokens=max_tokens)
    primary, fallback = _order_models(azure, gemini, prefer)
    return primary.bind_tools(tools).with_fallbacks(
        [fallback.bind_tools(tools)],
        exceptions_to_handle=(Exception,),
    )


def detect_provider(response) -> str:
    """Best-effort detection of which model served the response for trace observability."""
    meta = getattr(response, "response_metadata", {}) or {}
    model_name = str(meta.get("model_name") or meta.get("model") or "").lower()
    if "gpt" in model_name or "azure" in str(meta).lower():
        return f"Azure OpenAI ({model_name or settings.AZURE_OPENAI_DEPLOYMENT})"
    if "gemini" in model_name:
        return f"Gemini ({model_name})"
    return "Primary/Fallback LLM"