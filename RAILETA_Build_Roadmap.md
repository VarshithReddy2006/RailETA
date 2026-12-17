# RAILETA — 4-Day Decoupled Build Plan & Execution Roadmap

> **Event:** Winter Hacks 2026 (WeMakeDevs × AWS Builder Center) | **Dates:** 17–20 December 2026  
> **Team:** Varshith, Shashank, Trishank, Bhanu  
> **Sources Aligned:** [RAILETA_PRD.md](./RAILETA_PRD.md), [RAILETA_TRD.md](./RAILETA_TRD.md), [RAILETA_4_Day_Execution_Plan.md](./RAILETA_4_Day_Execution_Plan.md)

---

## 1. Architecture for Minimum Interdependency

### 1.1 Resolving Role Conflicts (PRD/TRD vs. 4-Day Plan)
`RAILETA_TRD.md` (Section 4) and `RAILETA_4_Day_Execution_Plan.md` (Section 1) assign overlapping owners to the same modules (e.g., both Bhanu and Shashank on `journey_api`, both Varshith and Shashank on `frontend_app`). **To eliminate merge conflicts and waiting time, this roadmap standardizes on strict single-owner directory boundaries:**

| Member | Primary Role | Exclusive Folder / Module Ownership | Never Edits (Without PR Review) |
| --- | --- | --- | --- |
| **Varshith** | **Frontend Lead** | `frontend/` (`src/pages/`, `src/components/`, `src/api/`, `src/mocks/`) | `backend/`, `infra/` |
| **Shashank** | **Prediction & ML Lead** | `backend/app/ml/`, `backend/app/services/propagation.py`, `backend/app/services/explanation.py`, `backend/tests/ml/` | `frontend/`, `infra/`, `backend/app/db/` |
| **Trishank** | **Data, Risk & Alerts Logic Lead** | `backend/app/data/`, `backend/app/services/data_provider.py`, `backend/app/services/connection_risk.py`, `backend/app/services/alternatives.py`, `backend/app/services/alert_logic.py`, `backend/tests/data_risk/` | `frontend/`, `infra/`, `backend/app/ml/` |
| **Bhanu** | **Cloud Infra, API Wiring & Persistence Lead** | `infra/`, `backend/app/main.py`, `backend/app/api/`, `backend/app/db/`, `backend/app/schemas/` (frozen in Phase 0), `README.md`, `.github/` | `frontend/src/components/`, `backend/app/ml/`, `backend/app/data/` |

### 1.2 How Zero-Wait Parallelism Works (Contract-First Isolation)
Instead of waiting for upstream code to be written, **every member develops against frozen JSON/Pydantic contracts from Hour 2**:
1. **Varshith** builds all 6 UI screens against `frontend/src/mocks/apiMock.ts` (matching the frozen API contract). He flips a single env flag (`VITE_USE_MOCK=false`) when Bhanu's API Gateway URL is ready.
2. **Shashank** builds the baseline predictor, Monte Carlo quantile aggregator (`P10 <= P50 <= P90`), LightGBM quantile models, and explanation generator as **pure Python functions** taking Pydantic objects and returning `PredictionOutput`. He tests locally with `pytest` without needing DynamoDB or AWS.
3. **Trishank** builds canonical railway fixtures (including a **Winter Fog Corridor** scenario aligned with the Winter Hacks theme), freshness/provenance normalization, `connection_risk` evaluator, and `alternatives` ranker as **pure Python functions** + JSON fixtures. He tests `connection_risk` with synthetic quantiles without waiting for Shashank's ML engine.
4. **Bhanu** deploys the AWS backbone (API Gateway + Lambda/Mangum + DynamoDB + S3 + Amplify/CloudFront + CloudWatch) on **Day 1 using stubbed route handlers**. At scheduled Integration Sync Gates, he imports Shashank's and Trishank's already-tested services into `backend/app/api/`.

---

## 2. Complete Dependency Map (Only 6 Thin Interfaces)

There are **zero continuous dependencies** inside work blocks. Teammates only depend on these 6 frozen handoffs:

| ID | Producer → Consumer | Exact Artifact / Contract | Needed By | How Consumer Works Before Handoff |
| --- | --- | --- | --- | --- |
| **D1** | **Bhanu** → All | Fresh public GitHub repo (`raileta`), branch protection, `.gitignore`, folder skeleton | **Day 1, 11:30 IST** | Local scratch / PRD reading |
| **D2** | **Shashank + Bhanu + Trishank** → All | Frozen `backend/app/schemas/` + `contracts/openapi_examples.json` (request/response, `source_type`, `risk_band` enum) | **Day 1, 12:30 IST** | Agreed in Phase 0 workshop |
| **D3** | **Trishank** → Shashank & Bhanu | `backend/app/data/fixtures/` (canonical train routes, section runtimes, winter-fog scenario presets, timetable candidates) | **Day 1, 18:00 IST** | Shashank uses 1 inline test fixture in `tests/ml/` until D3 merges |
| **D4** | **Bhanu** → Varshith | Live HTTPS AWS API Gateway base URL + CORS enabled (`GET /health`, `POST /v1/journeys/plan`) | **Day 2, 13:00 IST** | Varshith builds full UI with `apiMock.ts` |
| **D5** | **Shashank + Trishank** → Bhanu | Tested Python service modules (`predict_route`, `evaluate_connection_risk`, `get_alternatives`, `normalize_update`) | **Day 2, 17:00 IST** | Bhanu wires DynamoDB + Lambda using contract stubs |
| **D6** | **All** → Bhanu | Frozen feature candidate + verified P0 tests + AWS proof screenshots/logs + README sections | **Day 4, 14:00 IST** | Bhanu pre-builds demo script & video structure |

---

## 3. Master 4-Day Phase & Block Roadmap

> **Timeline Context:** Hackathon runs **17 Dec 2026 (10:30 IST)** through **20 Dec 2026 (23:59 IST)**. Internal submission target is **20 Dec, 22:00 IST** (2-hour safety buffer).

---

### DAY 1 — 17 December 2026: Contract Freeze & Parallel Foundation

#### Phase 0: Alignment, Repo & Contract Freeze (10:30 – 12:30 IST)
**Goal:** Eliminate every ambiguity before anyone writes feature code. All 4 members collaborate for 2 hours, then split cleanly.

| Block | Owner | Tasks to Complete | Depends On | Exit Criteria |
| --- | --- | --- | --- | --- |
| **Block 0A: Repo & Eligibility Gate** | **Bhanu** | 1. Create fresh public GitHub repo `raileta` (post-hackathon start).<br>2. Push base directory tree (`frontend/`, `backend/`, `infra/`, `contracts/`, `docs/`), `.gitignore`, `.env.example`, MIT/Apache license.<br>3. Verify all 4 members have push access & SheerID AWS Builder Center student verification is submitted/active. | None | All 4 members clone repo; initial commit timestamp is inside event window. |
| **Block 0B: Scope & Theme Lock** | **All** *(Shashank facilitates)* | 1. Lock P0 (FR-01 to FR-08) vs P1 (FR-09 to FR-11).<br>2. Lock the **Golden Demo Corridor** (e.g., Delhi/North India Winter Fog corridor OR `HYB → VSKP` with a Winter Fog disruption preset so it fits the Winter Hacks theme cleanly).<br>3. Confirm hosting choice: **Amplify OR S3+CloudFront** (pick one now, no switching later). | None | Written `docs/scope_and_demo_corridor.md` merged. |
| **Block 0C: API & Data Schema Freeze** | **Shashank + Trishank + Bhanu** | 1. Freeze Pydantic schemas in `backend/app/schemas/`: `JourneyPlanRequest`, `JourneyPlanResponse`, `CanonicalUpdate`, `ArrivalQuantiles`, `ConnectionAssessment`, `ExplanationDriver`, `ErrorEnvelope`.<br>2. Freeze enums: `source_type` (`LIVE \| HISTORICAL \| SIMULATED`), `freshness_status` (`FRESH \| STALE \| UNAVAILABLE \| NOT_APPLICABLE`), `risk_band` (`SAFE \| AT_RISK \| HIGH_RISK \| DEPARTED`), `method` (`BASELINE \| LIGHTGBM_QUANTILE`).<br>3. Commit `contracts/openapi_examples.json` with sample request & response payloads. | 0A, 0B | **D2 Complete:** Contract PR merged; nobody changes field names without group approval. |
| **Block 0D: UI Wireframe & State Spec** | **Varshith** | 1. Sketch component tree for 6 PRD screens (Landing/Setup, Journey Dashboard, Prediction Detail, Connection Assessment, Scenario Lab, Alert Confirmation).<br>2. Define UI state contract (`loading`, `empty`, `stale`, `simulated`, `error`, `success`). | 0B | Component map committed in `docs/ui_spec.md`. |

**Phase 0 Exit Gate (12:30 IST):** Repo live, schemas frozen (`D2`), UI tree agreed, AWS hosting path chosen. **Zero cross-person blocking begins now.**

---

#### Phase 1: Isolated Vertical Skeletons (13:30 – 21:30 IST)
**Goal:** Every teammate builds and tests their own vertical slice independently.

| Block | Owner | Tasks to Complete | Depends On | Exit Criteria |
| --- | --- | --- | --- | --- |
| **Block 1A: React App & Typed Mock Layer** | **Varshith** | 1. Scaffold Vite + React + TypeScript + Tailwind/CSS + Recharts/chart lib in `frontend/`.<br>2. Generate/write TypeScript interfaces matching `contracts/openapi_examples.json`.<br>3. Build `src/api/client.ts` with `VITE_USE_MOCK` toggle and `src/mocks/apiMock.ts` returning realistic `AT_RISK` / `SAFE` / `SIMULATED` responses. | D1, D2 | `npm run build` passes; app boots locally with typed mock layer. |
| **Block 1B: Landing Form & Shell UI** | **Varshith** | 1. Build Journey Setup form (train ID, origin, destination, date, optional connecting train departure `D`, min transfer time `M` with `USER_CONFIGURED` notice, scenario initial delay).<br>2. Add client-side validation & actionable error messages (FR-01).<br>3. Build layout header + persistent provenance legend (`LIVE / HISTORICAL / SIMULATED`). | 1A | User can submit form locally and transition to a mocked dashboard skeleton. |
| **Block 1C: FastAPI Core & Baseline Predictor Interface** | **Shashank** | 1. Create `backend/app/ml/predictor.py` (`predict_section(context)` interface returning `runtime_p10/p50/p90`, `method`, `model_version`, `warnings`).<br>2. Implement **deterministic Baseline Predictor** (scheduled section runtime / fixture median + clamped bounds, rejecting negative durations).<br>3. Implement `backend/app/services/propagation.py` (section-by-section `departure_i = arrival_i + dwell_i`, `arrival_{i+1} = departure_i + runtime_i`, anchoring to latest observed update). | D1, D2 | `pytest` passes unit tests for single-section & multi-section baseline propagation locally. |
| **Block 1D: Canonical Fixtures & Data Provider** | **Trishank** | 1. Author `backend/app/data/fixtures/routes.json` (sections, scheduled runtimes, dwell times, station codes) and `scenarios.json` (Normal, Moderate Delay, Severe Winter Fog presets) + `timetable_alternatives.json`.<br>2. Implement `backend/app/services/data_provider.py`: normalize `observed_at` & `retrieved_at` to UTC ISO-8601, attach `source_type` & `source_name`, reject malformed records, compute freshness (`15 min` default threshold → `STALE` flag). | D1, D2 | **D3 Complete:** Fixtures + normalizer pass unit tests for valid, stale, and malformed records. |
| **Block 1E: Connection Risk Pure Engine** | **Trishank** | 1. Implement `backend/app/services/connection_risk.py` with exact PRD Section 8 rules (`DEPARTED`, `SAFE`, `AT_RISK`, `HIGH_RISK`).<br>2. Enforce `USER_CONFIGURED` fallback when station minimum transfer time is unavailable.<br>3. Write boundary tests (exact equality `P90 + M == D`, `P50 + M == D`, `D <= now`). | D2 | 100% pass on risk-band boundary unit tests. |
| **Block 1F: AWS Backbone & Stubbed API Deployment** | **Bhanu** | 1. Write `infra/` (AWS SAM `template.yaml` or CDK) provisioning: **API Gateway HTTP API**, **Lambda (Python 3.12 + FastAPI/Mangum)**, **DynamoDB table** (single-table `PK`/`SK` per TRD Sec 9), **S3 bucket** (for fixtures/models), and **CloudWatch** log group.<br>2. Create `backend/app/main.py` + `backend/app/api/routes.py` with `GET /health` and stubbed `POST /v1/journeys/plan` returning contract JSON.<br>3. Deploy frontend hosting skeleton (Amplify or S3+CloudFront) and configure narrow CORS. | D1, D2 | Public HTTPS `/health` returns `200 OK` from AWS API Gateway; deployed frontend URL opens in signed-out browser. |

**Day 1 Sync Gate (21:00 – 21:30 IST):**
- Merge PRs from 1A–1F into `main`.
- Confirm **D3** (Trishank's fixtures) is merged so Shashank can pull real corridor data on Day 2 morning.
- Verify deployed AWS `/health` endpoint responds.

---

### DAY 2 — 18 December 2026: Core Intelligence & End-to-End Integration

#### Phase 2: Prediction Engine, Risk Intelligence & Persistence (09:00 – 17:00 IST)
**Goal:** Replace stubs with real algorithms and DynamoDB persistence while keeping teammates decoupled until the 17:00 integration merge.

| Block | Owner | Tasks to Complete | Depends On | Exit Criteria |
| --- | --- | --- | --- | --- |
| **Block 2A: Journey Dashboard & Prediction Timeline UI** | **Varshith** | 1. Build **Journey Dashboard** (route summary, `observed_at` & `retrieved_at`, `LIVE/HISTORICAL/SIMULATED` badge, `STALE` warning banner).<br>2. Build **Prediction Detail** (P10/P50/P90 arrival window chart, scheduled vs. predicted comparison, station-by-station delay propagation table). | 1B (Mocked) | All dashboard & chart components render cleanly using `apiMock.ts`. |
| **Block 2B: Connection Assessment & Scenario Lab UI** | **Varshith** | 1. Build **Connection Assessment** card (`SAFE / AT_RISK / HIGH_RISK / DEPARTED` badge, transfer buffer calculation display from API, `USER_CONFIGURED` label, alternative train list).<br>2. Build **Scenario Lab** controls (preset buttons: Clear, Moderate Delay, Severe Winter Fog + delay slider) ensuring every scenario output carries a persistent `SIMULATED` badge. | 2A (Mocked) | Full UI flow works end-to-end on mocks including loading, empty, stale, and API-error retry states. |
| **Block 2C: Route-Level Monte Carlo & Quantile Ordering** | **Shashank** | 1. Implement **route-level Monte Carlo sampling** in `propagation.py` (sample each section runtime from predicted quantiles, propagate through remaining sections, compute route `P10/P50/P90` from total-arrival samples — never sum segment quantiles).<br>2. Enforce `P10 <= P50 <= P90` invariant, output horizon, and independence assumption note. | 1C, D3 | `pytest` proves monotonic quantiles and correct propagation across 5+ sections using Trishank's route fixtures. |
| **Block 2D: LightGBM Quantile Training & Fallback** | **Shashank** | 1. Prepare chronological/journey-grouped train/val/test split (or validate dataset availability; if insufficient real historical data exists, build clean training pipeline + mark ML `EXPERIMENTAL` and keep `BASELINE` primary per PRD Sec 10).<br>2. Train `q=0.10, 0.50, 0.90` LightGBM models; compute MAE, pinball loss, P10–P90 empirical coverage.<br>3. Save model artefact for S3 upload & wire automatic fallback to `BASELINE` if model load fails or dataset is inadequate. | 2C | Model metrics logged in `docs/model_eval.md`; fallback path unit-tested. |
| **Block 2E: Alternatives Ranker & Scenario Adapter** | **Trishank** | 1. Implement `backend/app/services/alternatives.py`: filter `timetable_alternatives.json` for later feasible connections (`D_alt >= P50 + M` / `P90 + M`), rank by expected arrival, attach source & timestamp.<br>2. Build scenario adapter (`apply_scenario(train_id, delay_minutes, disruption_factor, preset_id)`) ensuring all simulated updates force `source_type="SIMULATED"` and `quality_flags=["SIMULATED_INPUT"]`. | 1D, 1E | Unit tests verify scenario provenance cannot leak as `LIVE` and alternatives filter/rank accurately. |
| **Block 2F: DynamoDB Repository & Route Orchestration** | **Bhanu** | 1. Implement `backend/app/db/dynamodb_repo.py`: `save_journey()`, `save_prediction_run()`, `get_journey(journey_id)` using single-table PK/SK (`JOURNEY#{id}`, `META`, `PREDICTION#{ts}`).<br>2. Build API routes in `backend/app/api/`: `POST /v1/journeys/plan`, `GET /v1/journeys/{id}`, `POST /v1/journeys/{id}/simulate`, `GET /v1/trains/{id}/updates`, `GET /v1/stations/{code}/transfer-config`.<br>3. Wire structured correlation/request IDs in CloudWatch logs (no PII). | 1F, D2 | Local + deployed API saves & reloads journeys in DynamoDB (initially with contract stub services). |

---

#### Phase 3: Live End-to-End Integration (17:00 – 22:00 IST)
**Goal:** Plug Shashank's and Trishank's pure modules into Bhanu's FastAPI/AWS layer, and switch Varshith's UI from mocks to live AWS API Gateway.

| Block | Owner | Tasks to Complete | Depends On | Exit Criteria |
| --- | --- | --- | --- | --- |
| **Block 3A: Backend Service Integration** | **Bhanu** *(with Shashank & Trishank on call)* | 1. Replace stub calls in `backend/app/api/` with Trishank's `data_provider`, `connection_risk`, `alternatives` and Shashank's `propagation` + `predictor`.<br>2. Upload S3 model/fixture artefacts and configure Lambda env vars (`S3_BUCKET`, `DYNAMODB_TABLE`).<br>3. Deploy updated Lambda package (verify size/cold start; keep baseline active if LightGBM exceeds Lambda limits or use container/layer). | 2C/2D (D5), 2E (D5), 2F | `curl` / Postman against AWS API Gateway URL runs full prediction and persists to DynamoDB. |
| **Block 3B: Frontend-to-AWS Cutover** | **Varshith + Bhanu** | 1. Point `VITE_API_BASE_URL` to Bhanu's AWS API Gateway endpoint (`D4`).<br>2. Test CORS, timezone rendering, and `POST /v1/journeys/plan` → `GET /v1/journeys/{id}` reload flow.<br>3. Run the 3 scripted Day 2 scenarios: **No Delay (`SAFE`)**, **Moderate Delay (`AT_RISK`)**, **Severe Winter Fog (`HIGH_RISK`)**. | 2B, 3A (D4) | Deployed React app on AWS executes all 3 scenarios against live AWS API Gateway + DynamoDB. |

**Day 2 Sync Gate (22:00 IST):** End-to-end deployed app works for P0 journey planning, prediction, connection risk, and DynamoDB persistence.

---

### DAY 3 — 19 December 2026: Explainability, Alerts, Polish & Feature Freeze

#### Phase 4: Explainability, AWS Value-Add & P1 Completion (09:00 – 18:00 IST)
**Goal:** Complete explanations (FR-06), SNS/EventBridge AWS proof (FR-10), UI edge cases, and P0 hardening.

| Block | Owner | Tasks to Complete | Depends On | Exit Criteria |
| --- | --- | --- | --- | --- |
| **Block 4A: Explanation Engine** | **Shashank** | 1. Implement `backend/app/services/explanation.py`: return ≥ 3 human-readable drivers (e.g., current delay contribution, winter fog/section disruption factor, dwell-time accumulation, data freshness penalty) + feature contributions if LightGBM active + explicit model limitations.<br>2. Add regression tests for missing data, quantile-crossing guards, and deterministic reproducibility. | 2C, 2D | `POST /plan` and `/simulate` return populated `explanation.drivers` array (≥ 3 items). |
| **Block 4B: Alert Logic & SNS / EventBridge** | **Trishank** *(logic)* + **Bhanu** *(AWS)* | 1. **Trishank:** Implement `alert_logic.py` (threshold evaluation: trigger alert if risk transitions to `AT_RISK` or `HIGH_RISK`, format non-PII message with provenance notice).<br>2. **Bhanu:** Provision **Amazon SNS** topic + verified test email subscription; implement `POST /v1/journeys/{id}/alerts` persisting `ALERT#{id}` in DynamoDB and sending opt-in SNS test notification.<br>3. **Bhanu (Conditional P1):** Add **EventBridge** scheduled rule → Lambda refresh only if SNS + core paths are 100% stable by 15:00 IST; otherwise cut EventBridge cleanly. | 3A | Verified SNS alert email/notification delivered and logged in CloudWatch. |
| **Block 4C: Explanation UI, Alert UI & Polish** | **Varshith** | 1. Build **Explanation Panel** showing top drivers, last updated timestamp, source badge, and "Prediction vs Official Status" disclaimer.<br>2. Build **Alert Confirmation** component (subscribe trigger, status badge, notice that alerts depend on update availability).<br>3. Add **Journey History reload** input (`journey_id` lookup) and polish mobile/tablet responsive layout. | 3B, 4A (contract already frozen) | All 6 PRD screens rendered cleanly with real API data and zero console errors. |
| **Block 4D: Regression & AWS Evidence Pass** | **Bhanu** | 1. Verify S3 object paths, DynamoDB items, CloudWatch logs with request IDs, and IAM least-privilege roles (zero hardcoded keys).<br>2. Capture initial AWS architecture proof screenshots (API Gateway metrics, Lambda logs, DynamoDB table items, S3 bucket, SNS delivery). | 4A, 4B, 4C | Candidate release deployed and passing all scripted scenarios on public URL. |

---

#### Phase 5: Integration Lock & Feature Freeze (18:00 – 21:30 IST)
**Goal:** Lock all features by 21:00 IST so Day 4 is 100% testing, docs, and demo recording.

| Block | Owner | Tasks to Complete | Depends On | Exit Criteria |
| --- | --- | --- | --- | --- |
| **Block 5A: End-to-End Integration Merge** | **Bhanu + All** | 1. Merge 4A, 4B, 4C into `main` and deploy release candidate.<br>2. Run full automated `pytest` suite + frontend `npm run build` + `tsc --noEmit`. | 4A–4D | **Feature Freeze at 21:00 IST.** Only bug fixes, copy edits, and docs allowed afterward. |

---

### DAY 4 — 20 December 2026: Hardening, Verification, Demo & Submission

#### Phase 6: QA, Documentation, Demo Video & Submission (08:30 – 22:00 IST)
**Goal:** Bulletproof reliability, honest documentation, compelling <3-min YouTube demo, and submission with a 2-hour buffer.

| Block | Owner | Tasks to Complete | Depends On | Exit Criteria |
| --- | --- | --- | --- | --- |
| **Block 6A: Stand-up & Final Bug Triage (08:30–11:00)** | **All** | 1. 15-min stand-up at 08:30 IST: list only release-blocking defects.<br>2. **Varshith:** Responsive QA, verify badges (`SIMULATED`/`STALE`), timestamps, chart labels, retry states.<br>3. **Shashank:** Validate quantile ordering (`P10 <= P50 <= P90`), baseline fallback, API latency.<br>4. **Trishank:** Run full test matrix (provenance preservation, stale data flag, all 4 risk boundaries, alternative ranking, SNS delivery).<br>5. **Bhanu:** Freeze production AWS deployment, verify CORS, zero secrets in repo (`git log` & `.env` scan). | 5A | **11:00 IST Code Freeze:** All tests green; production URL frozen. |
| **Block 6B: Technical Write-up & README (11:00–14:00)** | **Shashank + Trishank + Bhanu** | 1. **Shashank:** Write Prediction Engine, Evaluation Metrics (honest MAE/pinball/coverage or baseline disclaimer), and Model Limitations section.<br>2. **Trishank:** Write Data Provenance, Scenario Definitions, and Railway Data Limitations section.<br>3. **Bhanu:** Write Architecture Diagram, AWS Services Used, Local Setup, Deployment Steps, and **AI Tools Disclosure (Antigravity Pro)** in `README.md` + hackathon submission write-up. | 6A (D6) | **14:00 IST:** Complete `README.md` and submission text reviewed by all 4 members. |
| **Block 6C: Demo Recording & Editing (< 3 min) (14:00–17:30)** | **Varshith + Bhanu** | 1. Follow PRD Section 11 narrative (target **2m 30s**, strictly **< 3m 00s**):<br>   - *0:00–0:25:* Passenger problem & Winter Fog context.<br>   - *0:25–1:00:* Open deployed RailETA URL; enter journey + connection; highlight `SIMULATED` provenance.<br>   - *1:00–1:40:* Show P10/P50/P90 timeline, section propagation, and connection shifting `SAFE` → `AT_RISK` / `HIGH_RISK` under Winter Fog scenario + Explanation drivers.<br>   - *1:40–2:20:* Show **live AWS proof** (Network tab hitting API Gateway, DynamoDB persisted item reload, CloudWatch log, SNS test alert).<br>   - *2:20–2:35:* Differentiator close.<br>2. Upload to YouTube (Public or Unlisted). | 6A, 6B | **17:30 IST:** Video uploaded and verified under 3:00. |
| **Block 6D: Signed-Out Audit & Submission (18:00–22:00)** | **Bhanu** *(verified by All)* | 1. Open **Incognito / Signed-Out Browser** and verify:<br>   - Public GitHub repo URL loads and has no secrets.<br>   - Deployed AWS frontend URL loads and runs the primary flow.<br>   - YouTube video plays smoothly without login.<br>2. Confirm all 4 members' AWS Builder Center SheerID student verifications.<br>3. Submit single team entry on Winter Hacks portal by **22:00 IST** (2-hour buffer before 23:59 IST deadline). | 6B, 6C | Submission confirmation screenshot shared with team before 22:00 IST. |

---

## 4. Cutline & Risk Triggers (Keep Scope Safe)

If any block slips past its Sync Gate, apply these pre-approved cuts immediately—**never jeopardize the P0 end-to-end demo**:

| Trigger Condition | Immediate Decision | Owner |
| --- | --- | --- |
| LightGBM training data is too small/noisy OR package exceeds Lambda limit by **Day 2, 16:00 IST** | Keep **Deterministic Baseline + Monte Carlo** as active predictor; mark ML experimental in `README.md`. | Shashank |
| EventBridge scheduled refresh isn't working cleanly by **Day 3, 15:00 IST** | Cut EventBridge; keep **on-demand SNS test alert** from `POST /alerts` as the notification proof. | Bhanu + Trishank |
| Alternative timetable ranking causes UI/API delays by **Day 3, 16:00 IST** | Show user-entered alternative check or static fixture card with clear source label; cut multi-train ranking. | Trishank |
| Live Demo recording fails or AWS shows transient latency at **Day 4, 17:00 IST** | Record using the **frozen deterministic Winter Fog scenario** on the deployed URL. | Bhanu + Varshith |
