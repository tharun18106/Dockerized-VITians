# API Contract (Frontend ↔ Backend)

Lock this contract early so Frontend and Backend/AI can develop in parallel using mock data.

---

## 1. `GET /health`
Verifies backend availability, CORS, and whether required API keys are loaded.

**Response (`200 OK`):**
```json
{
  "status": "ok",
  "service": "ai-cloud-backend",
  "ai_key_loaded": false,
  "cloud_project": "your_project_id_here"
}
```

---

## 2. `POST /api/analyze` (Stub — Customize for Your Idea)
Primary endpoint for your core 2-minute demo flow.

**Request:**
```json
{
  "input": "Sample cloud log, architecture prompt, or config payload",
  "context": {}
}
```

**Response (`200 OK`):**
```json
{
  "summary": "High-level diagnosis or result",
  "recommendations": [
    "Actionable step 1",
    "Actionable step 2"
  ],
  "metadata": {
    "source": "stub"
  }
}
```
