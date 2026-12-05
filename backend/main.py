import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

ROOT_ENV = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(ROOT_ENV)

from ai.router import router as ai_router
from sentinel.router import router as sentinel_router
from services.router import router as services_router

app = FastAPI(title="Project Sentinel — Autonomous Operations API", version="0.2.0")

frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173")
allowed_origins = list({frontend_url, "http://localhost:5173", "http://127.0.0.1:5173"})

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(services_router)
app.include_router(sentinel_router)
app.include_router(ai_router)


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
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    ai_key_loaded = bool(api_key and api_key != "your_gemini_api_key_here")
    return {
        "status": "ok",
        "service": "project-sentinel-backend",
        "ai_key_loaded": ai_key_loaded,
        "cloud_provider": os.getenv("CLOUD_PROVIDER", "unset"),
        "cloud_project": os.getenv("CLOUD_PROJECT_ID", "unset"),
    }


@app.post("/api/analyze", response_model=AnalyzeResponse)
def analyze(payload: AnalyzeRequest) -> AnalyzeResponse:
    """Quick diagnostic endpoint."""
    preview = payload.input.strip()[:120]
    return AnalyzeResponse(
        summary=f"Sentinel received diagnostic query ({len(payload.input)} chars): {preview}",
        recommendations=[
            "Use POST /sentinel/scan to run full anomaly detection & AI RCA.",
            "Use POST /services/chaos to simulate a live cloud failure.",
        ],
        metadata={"source": "project-sentinel", "context_keys": list(payload.context.keys())},
    )
