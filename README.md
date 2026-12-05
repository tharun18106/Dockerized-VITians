# AI + Cloud Hackathon Monorepo

> Placeholder project name — rename the folder and GitHub repo once finalized.

## Structure

```text
.
├── frontend/        # React + Vite dashboard UI
├── backend/         # FastAPI server (AI + Cloud endpoints)
├── docs/            # API contract & architecture notes
├── scripts/         # Local dev & helper scripts
├── .env.example     # Shared environment template
└── README.md        # Setup & API contract overview
```

## Quick Start

### 1. Configure environment
```bash
cp .env.example .env
```
Fill in your `GEMINI_API_KEY` and cloud variables inside `.env`.

### 2. Start the Backend (`/backend`)
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```
Verify: open `http://localhost:8000/health`

### 3. Start the Frontend (`/frontend`)
```bash
cd frontend
npm install
npm run dev
```
Verify: open `http://localhost:5173` — it should display `"status": "ok"` from the backend with no CORS errors.

---

## API Contract (v0.1)

See [docs/API_CONTRACT.md](docs/API_CONTRACT.md) for full request/response schemas.

| Method | Endpoint | Purpose | Status |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Connectivity, CORS & env check | Ready |
| `POST` | `/api/analyze` | Primary AI + Cloud action (stubbed) | Stubbed |

---

## Team Git Workflow (4 Members)
- **Never commit directly to `main`** once the skeleton is pushed.
- Create feature branches:
  - `feat/frontend-ui`
  - `feat/backend-cloud`
  - `feat/ai-pipeline`
  - `chore/demo-scripts`
- Merge via PRs at integration checkpoints.
