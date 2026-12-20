# RailETA

**Winter-Aware Railway ETA Uncertainty, Delay Propagation & Connection Risk Intelligence (AWS Serverless)**

RailETA helps Indian Railways passengers understand not just whether a train is delayed *now*, but how winter fog and corridor disruptions propagate downstream into **P10 / P50 / P90 arrival windows**, **transfer connection risk** (`SAFE`, `AT_RISK`, `HIGH_RISK`, `DEPARTED`), **feasible alternative trains**, and **Amazon SNS alerts**.

- **Live Frontend (AWS Amplify Hosting):** `https://main.d2ltip3dgfto05.amplifyapp.com`
- **Live Backend API (Amazon API Gateway HTTP API):** `https://3l38hqdeqk.execute-api.ap-southeast-2.amazonaws.com`
- **Health Check:** `GET https://3l38hqdeqk.execute-api.ap-southeast-2.amazonaws.com/health`

---

## Architecture

```mermaid
flowchart LR
    User["Passenger / Operator Browser"] -->|"HTTPS (React + Vite + Tailwind + Leaflet)"| Amplify["AWS Amplify Hosting (ap-southeast-2)"]
    User -->|"REST JSON over HTTPS"| APIGW["Amazon API Gateway (HTTP API)"]
    APIGW -->|"AWS_PROXY (Payload v2.0)"| Lambda["AWS Lambda (Python 3.12 + FastAPI + Mangum)"]
    Lambda -->|"Single-Table Read/Write"| DDB["Amazon DynamoDB (JourneyTable)"]
    Lambda -->|"Private Fixtures Bucket"| S3["Amazon S3 (Fixtures & Model Artefacts)"]
    Lambda -->|"Alert Notifications"| SNS["Amazon SNS (AlertsTopic -> Email)"]
    APIGW -->|"Access Logs"| CW["Amazon CloudWatch Logs"]
    Lambda -->|"Request ID & Latency Logs"| CW
```

### AWS Services Used (`infra/template.yaml`)

| AWS Service | Role in RailETA | Resource / Proof |
| --- | --- | --- |
| **AWS Amplify Hosting** | Serves the production React + TypeScript SPA over HTTPS | App `d2ltip3dgfto05` (`main` branch) |
| **Amazon API Gateway (HTTP API)** | Public HTTPS ingress, route throttling on `/v1/admin/*`, access logging | `HttpApi` (`raileta-http`) |
| **AWS Lambda** | Serverless FastAPI inference, risk scoring, and orchestration via Mangum | `raileta-api` (Python 3.12, 512 MB, least-privilege IAM) |
| **Amazon DynamoDB** | Single-table persistence (`JOURNEY#{id}` for `META`, `PREDICTION#{ts}`, `ALERT#{id}`, plus admin weather/fleet state) | `JourneyTable` (on-demand billing) |
| **Amazon S3** | Private versioned storage (Public Access Block enabled) for canonical route/timetable fixtures | `raileta-fixtures-<account>-ap-southeast-2` |
| **Amazon SNS** | Email notification delivery when passengers subscribe to connection risk alerts | `AlertsTopic` (`sns:Publish` from Lambda) |
| **Amazon CloudWatch Logs** | Structured JSON access logs and Lambda correlation logs (`X-Request-ID`, zero PII/secrets) | `/aws/lambda/raileta-api`, `/aws/apigateway/raileta-http` |

---

## API Overview

| Method & Path | Purpose |
| --- | --- |
| `GET /health` | Service health, contract version, and runtime environment (`aws` / `local`) |
| `POST /v1/journeys/plan` | Compute P10/P50/P90 ETA propagation, connection risk, alternatives, drivers, and persist to DynamoDB |
| `GET /v1/journeys/{journey_id}` | Reload persisted journey prediction and metadata from DynamoDB |
| `POST /v1/journeys/{journey_id}/simulate` | Re-run scenario presets (`clear`, `moderate_delay`, `winter_fog`, `severe_fog`) or custom delay/disruption |
| `POST /v1/journeys/{journey_id}/alerts` | Evaluate alert policy (`alert_logic.py`), persist `ALERT#{id}`, and publish via Amazon SNS |
| `GET /v1/trains/{train_id}/updates` | Return normalized train updates and source freshness/provenance metadata |
| `GET /v1/stations/{station_code}/transfer-config` | Return station minimum transfer time or explicit `USER_CONFIGURED` fallback |
| `GET/POST/DELETE /v1/admin/*` | Admin Operations Control Center fleet/weather endpoints (protected by `X-Admin-Key` in AWS) |

---

## Prediction Methodology, Evaluation & Limitations

- **Route Delay Propagation (`backend/app/services/propagation.py`):** Runs **1,000-sample Monte Carlo simulations** across downstream route sections using pure Python standard-library math so Lambda stays fast and dependency-light. Monotonic quantiles (`p10 <= p50 <= p90`) are enforced at every section and at destination arrival.
- **Active Predictor (`PREDICTOR_MODE=BASELINE`, `baseline-v1.0` in `backend/app/ml/predictor.py`):** Estimates section runtime quantiles from scheduled/historical section runtimes, dwell times, disruption/fog-corridor flags, and staleness uncertainty widening (`STALE_WIDENED_UNCERTAINTY`).
- **LightGBM Quantile Pipeline (`backend/app/ml/train.py`):** Supports training `q10`/`q50`/`q90` quantile models with grouped chronological train/validation/test splits (preventing journey-level data leakage) and quantile-crossing repair. An automated dataset audit requires at least **50 distinct empirical journey groups** (`MIN_DISTINCT_JOURNEY_GROUPS = 50`) without duplicate rows; when empirical training data or LightGBM runtime dependencies are absent, the pipeline keeps `BASELINE` active and marks ML experimental rather than training on synthetic duplicates.
- **Explanation Engine (`backend/app/services/explanation.py`):** `generate_explanation()` produces at least **3 deterministic `ExplanationDriver` items** per forecast covering initial delay anchor, corridor disruption factor, dwell & downstream propagation, data provenance/freshness (including `STALE` uncertainty widening), and model method/limitations.
- **Verification:** `audit_repository_fixtures()` verifies all 6 routes (91 total sections) with `0.0` min baseline scheduled consistency MAE and `1.0` P10–P90 coverage across fixtures. Full backend suite: `161` tests passing (`pytest backend/tests`).

---

## Data Provenance & Limitations

Every API response surfaces explicit provenance (`source.type`: `LIVE`, `HISTORICAL`, or `SIMULATED`; `freshness`: `FRESH` or `STALE`, 15-minute default threshold) and structured `warnings`:

- **Timetable & Transfer Fixtures (`backend/app/data/fixtures/`):**
  - `routes.json`: 6 routes (5 real Indian Railways corridors — `12728` Godavari SF Express, `12302` New Delhi–Howrah Rajdhani Express, `12740` Secunderabad–Visakhapatnam Garib Rath, `12734` Narayanadri Express, `12759` Charminar Express — plus `DEMO-101`) totaling 91 sections, derived from DataMeet India timetable fixtures (`HISTORICAL`) with station transfer baselines (e.g. `BZA` = 20 min; unknown stations fall back transparently to `USER_CONFIGURED`).
  - `sample_updates.json`: Static historical replay observations for `12728` and `12302` (including `STALE` flag coverage).
  - `scenarios.json`: 4 `SIMULATED` presets (`clear`, `moderate_delay`, `winter_fog`, `severe_fog`).
  - `timetable_alternatives.json`: Candidate connecting services for recovery recommendations (`get_alternatives`).
- **No Unapproved Scraping:** RailETA never scrapes restricted public portals at runtime. Live external railway API integration is optional via `RAILWAY_API_BASE_URL` / `RAILWAY_API_KEY`; without it, journeys run transparently in `HISTORICAL` or `SIMULATED` mode.
- **Simulation Note:** Admin fleet tracking simulates train movement, speed, and delay risk from fixture/custom corridor specs (`_TRAIN_BASE_SPECS`), not live GPS telemetry.

---

## Local Setup & Development

### Prerequisites
- Python 3.12+
- Node.js 22+ and npm

### 1. Backend (FastAPI)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt -r backend\requirements-dev.txt
```

Run tests:

```powershell
pytest backend\tests
```

Run the API locally (from `backend/`):

```powershell
cd backend
$env:APP_ENV = "local"
uvicorn app.main:app --reload
```

### 2. Frontend (React + Vite + TypeScript)

```powershell
cd frontend
npm ci
npm run dev
```

To point the local frontend at your local backend instead of mock data, create `frontend/.env.local`:

```env
VITE_USE_MOCK=false
VITE_API_BASE_URL=http://localhost:8000
VITE_ENABLE_ADMIN=false
```

Build and typecheck:

```powershell
cd frontend
npx tsc --noEmit
npm run build
```

### Local Development Notes

- **Backend Admin Auth:** For local runs, set `APP_ENV=local` (or `dev`/`development`/`test`/`mock`) or configure `ADMIN_API_KEY` and send `X-Admin-Key`; otherwise `/v1/admin/*` endpoints fail closed and return `403`. See [`.env.example`](.env.example).
- **Admin UI Switcher:** `VITE_ENABLE_ADMIN` must remain `false` for public builds (when `false`, the Admin Control switcher stays hidden unless an operator unlocks with `X-Admin-Key` in `sessionStorage`).
- **Voice Assistant:** The Voice Assistant tab lets passengers ask about their train, connection risk and alternatives in Indian languages, using Sarvam AI (speech-to-text, chat, text-to-speech). Set `SARVAM_API_KEY` for the backend (never in the frontend). Without it, `POST /v1/voice/query` returns `503`. On AWS, pass the key to `sam deploy` as `--parameter-overrides SarvamApiKey=...` on every deploy (omitting it turns voice off). The voice route is throttled to 2 requests/second in total, and audio and transcripts are never logged.

---

## AWS Deployment

Full deployment instructions for **AWS Amplify Hosting** (`frontend/`) and **AWS SAM** (`infra/template.yaml`) are documented in [`docs/deployment.md`](docs/deployment.md).

---

## AI Tool Disclosure & Hackathon Integrity

- **AI Coding Assistant Used:** **Antigravity Pro** was used during development for planning, boilerplate generation, debugging, test authoring, and documentation drafting, with all architectural decisions, contract freezes, AWS deployments, and verification checks reviewed by the team.
- **Hackathon Integrity:** Built from a fresh repository created for **Winter Hacks 2026** (17–20 December 2026) with zero committed credentials, `.env` files, or PII.

---

## Team

- **Bhanu Teja Gupta V** — Cloud Infra (SAM/IAM/DynamoDB/S3/SNS/Amplify), FastAPI Orchestration & Persistence
- **Varshith Reddy** — React + TypeScript UI, Leaflet Live Map & Admin Control Center
- **Shashank** — Section Predictor, Monte Carlo Delay Propagation, Explanation Engine & LightGBM Quantile Pipeline
- **Trishank** — Data Ingestion, Provenance/Freshness, Connection Risk, Alternatives & Alert Logic
