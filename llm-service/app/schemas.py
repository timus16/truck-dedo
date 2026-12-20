"""Pydantic v2 request/response models for the llm-service API."""

from pydantic import BaseModel, Field


class GenerateRequest(BaseModel):
    """Request body for POST /generate."""

    prompt: str = Field(..., description="User prompt text.")
    system: str | None = Field(
        default=None, description="Optional system message prepended to the chat."
    )
    max_tokens: int = Field(
        default=256, ge=1, description="Maximum number of tokens to generate."
    )
    temperature: float = Field(
        default=0.7, ge=0.0, le=2.0, description="Sampling temperature."
    )


class GenerateResponse(BaseModel):
    """Response body for POST /generate."""

    text: str = Field(
        ..., description="Generated text; stub replies start with '[stub] '."
    )
    backend: str = Field(
        ...,
        description=(
            "'stub', 'vllm', or 'stub(fallback)' when the vLLM backend errored "
            "and the deterministic stub answered instead."
        ),
    )


class HealthResponse(BaseModel):
    """Response body for GET /health."""

    status: str = "ok"
    service: str = "llm-service"
    backend: str