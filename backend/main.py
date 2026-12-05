import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

ROOT_ENV = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(ROOT_ENV)

app = FastAPI(title="AI + Cloud Hackathon API", version="0.1.0")

frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173")
allowed_origins = list({frontend_url, "http://localhost:5173", "http://127.0.0.1:5173"})

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class AnalyzeRequest(BaseModel):
    input: str = Field(..., min_length=1, description="Primary payload to analyze")
    context: dict[str, Any] = Field(default_factory=dict)


class AnalyzeResponse(BaseModel):
    summary: str
    recommendations: list[str]
    metadata: dict[str, Any] = Field(default_factory=dict)


@app.get("/health")
def health() -> dict[str, Any]:
    """Return service status, CORS readiness, and env key status."""
    api_key = os.getenv("GEMINI_API_KEY", "")
    ai_key_loaded = bool(api_key and api_key != "your_gemini_api_key_here")
    return {
        "status": "ok",
        "service": "ai-cloud-backend",
        "ai_key_loaded": ai_key_loaded,
        "cloud_provider": os.getenv("CLOUD_PROVIDER", "unset"),
        "cloud_project": os.getenv("CLOUD_PROJECT_ID", "unset"),
    }


@app.post("/api/analyze", response_model=AnalyzeResponse)
def analyze(payload: AnalyzeRequest) -> AnalyzeResponse:
    """Stub endpoint matching docs/API_CONTRACT.md for parallel frontend dev."""
    preview = payload.input.strip()[:120]
    return AnalyzeResponse(
        summary=f"Stub response received ({len(payload.input)} chars): {preview}",
        recommendations=[
            "Replace this stub with your AI model / cloud SDK call.",
            "Keep the response shape aligned with docs/API_CONTRACT.md.",
        ],
        metadata={"source": "stub", "context_keys": list(payload.context.keys())},
    )
