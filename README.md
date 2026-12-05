# Project Sentinel — Autonomous Cloud Operations (Dockerized-VITians)

TRIVORA 2026 prototype demonstrating **Observe → Detect → Investigate (Multi-Agent AI RCA) → Safeguard & Remediate → Verify → Learn**.

## Quick Start (Local)

1. **Configure `.env`** at the repo root:
   ```bash
   cp .env.example .env
   # Add GEMINI_API_KEY (optional — safe heuristic fallback works offline too)
   ```

2. **Start Backend** (`/backend`):
   ```bash
   cd backend
   source .venv/bin/activate
   pip install -r requirements.txt
   uvicorn main:app --reload --port 8000
   ```

3. **Start Frontend** (`/frontend`):
   ```bash
   cd frontend
   npm install
   npm run dev
   ```
   Open `http://localhost:5173`.

## Run with Docker Compose
```bash
docker compose up --build
```

## AI Output Evaluation
```bash
backend/.venv/bin/python scripts/eval_ai.py
```

## Documentation
- [API Contract](docs/API_CONTRACT.md)
- [Architecture & Cloud Deployment](docs/ARCHITECTURE.md)
