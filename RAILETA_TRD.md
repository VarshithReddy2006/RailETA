# RAILETA — Technical Requirements Document

*Architecture, data model, prediction engine, APIs and AWS deployment*

| Field | Value |
|---|---|
| **Project** | RAILETA - Intelligent Railway Delay Prediction and Journey Risk Management |
| **Event** | Winter Hacks 2026 \| WeMakeDevs x AWS Builder Center |
| **Team** | Varshith, Bhanu, Trishank, Shashank |
| **Version** | v1.0 \| 17 December 2026 |

**Core promise**

Predict how railway delays may evolve, show the uncertainty honestly, and help passengers understand whether a connection is still feasible.

Planning documents only. The working implementation, repository history and demo must reflect work created within the hackathon window.

## 1. Technical overview

The MVP uses a React + TypeScript frontend, a Python FastAPI backend, a modular prediction/risk engine, and AWS managed services. A single API contract serves both live-provider adapters and deterministic demo fixtures. The system must never confuse a simulated update with a live railway update.

> Recommended build strategy
> Implement a deterministic end-to-end baseline first. Add LightGBM quantile models behind the same predictor interface only when data quality and time permit. This guarantees a working product even if training data or model packaging becomes a blocker.

## 2. Proposed technology stack

| Layer | Choice | Reason / boundary |
| --- | --- | --- |
| Frontend | React + TypeScript + Vite; chart library of choice | Fast UI iteration, explicit types and reusable components. |
| Backend API | Python 3.12 + FastAPI + Pydantic | Python keeps feature engineering and LightGBM in the same runtime. |
| Prediction | Baseline predictor + LightGBM quantile models | Baseline is always available; quantile models improve forecasts when trained data supports them. |
| Explanations | Rule-based drivers first; LightGBM feature contributions / SHAP where validated | Avoid a brittle dependency on a large explanation stack for the first deployment. |
| Persistence | Amazon DynamoDB | Managed low-ops storage for journey and prediction records. |
| Object storage | Amazon S3 | Model artefacts, static export, fixtures and optional report assets. |
| Compute/API | Amazon API Gateway HTTP API + AWS Lambda | Serverless endpoint; deploy a FastAPI app through Mangum or use thin Lambda handlers. |
| Frontend hosting | AWS Amplify Hosting or S3 + CloudFront | Choose one path and deploy early; do not spend the hackathon comparing both. |
| Scheduled refresh | Amazon EventBridge + Lambda | Trigger periodic re-evaluation only for journeys with active subscriptions. |
| Notifications | Amazon SNS | Demonstrate one opt-in notification to a verified test destination. |
| Logs/metrics | Amazon CloudWatch | Central logs, errors, latency and operational visibility. |
| Engineering | GitHub, pytest, Pydantic models, Antigravity Pro | PR-based integration, automated checks and AI-assisted implementation reviewed by humans. |

## 3. High-level architecture

```text
Passenger browser
   |
   v
React + TypeScript (AWS Amplify or S3/CloudFront)
   | HTTPS
   v
Amazon API Gateway (HTTP API)
   |
   v
AWS Lambda - FastAPI/Mangum
   |-- Journey service ------> DynamoDB
   |-- Data adapter --------> approved provider / CSV fixture / simulator
   |-- Prediction service --> baseline predictor / LightGBM model from S3
   |-- Connection service --> risk band + timetable candidates
   |-- Alert service -------> SNS
   |
   +-- CloudWatch logs/metrics

EventBridge schedule --> refresh Lambda --> re-evaluate active journeys --> SNS
```

The architecture is intentionally modular: replacing the simulator with an approved railway data provider must not require changes to the prediction or connection-risk interfaces.

## 4. Service boundaries and responsibilities

| Service/module | Responsibilities | Owner |
| --- | --- | --- |
| journey_api | Request validation, orchestration, persistence, response contract. | Bhanu + Shashank |
| data_provider | Fetch/parse status updates; normalize station/train/time fields; attach provenance and freshness. | Trishank |
| route_runtime | Predict per-section runtime and optional dwell time; apply current observations. | Bhanu |
| delay_propagation | Roll estimates through remaining route sections using timetable and runtime predictions. | Bhanu + Trishank |
| connection_risk | Evaluate transfer buffer and SAFE/AT RISK/HIGH RISK/DEPARTED. | Trishank |
| alternative_service | Filter candidate departures by transfer feasibility and rank by expected arrival. | Trishank |
| explanation | Return human-readable factors, feature contributions and limitations. | Bhanu |
| aws_integration | Lambda packaging, API Gateway, DynamoDB, S3, EventBridge, SNS, IAM and deployment. | Shashank |
| frontend_app | Journey form, prediction panels, risk visuals, scenario controls and result states. | Varshith + Shashank |

## 5. Data ingestion and provenance

### 5.1 Source modes

| Mode | Description | Required UI treatment |
| --- | --- | --- |
| LIVE | Data returned by an approved, accessible provider/API. | Show provider name, observed_at and retrieval time. If stale, show STALE. |
| HISTORICAL | Archived timetable/running data used for model training or replay. | Show historical date and replay context; never imply current status. |
| SIMULATED | Team-authored scenario or generated update for the demo. | Persistent SIMULATED badge on every dependent chart/card/export. |

### 5.2 Canonical update schema

```json
{
  "train_id": "string",
  "station_code": "string",
  "observed_at": "ISO-8601 timestamp with timezone",
  "scheduled_arrival": "ISO-8601 timestamp or null",
  "actual_or_reported_arrival": "ISO-8601 timestamp or null",
  "delay_minutes": 0,
  "source_type": "LIVE | HISTORICAL | SIMULATED",
  "source_name": "string",
  "retrieved_at": "ISO-8601 timestamp",
  "quality_flags": ["STALE", "MISSING_FIELD"]
}
```

Normalize all timestamps to UTC in storage and return ISO-8601 timestamps with timezone offsets. Keep the source observation time separate from the system retrieval time. Reject malformed or contradictory records instead of silently coercing them.

### 5.3 Freshness policy

- Configure a maximum freshness threshold for a provider; the MVP default may be 15 minutes but must be configurable and described as an application policy, not an official railway standard.

- If an update exceeds the threshold, keep it visible as stale and widen uncertainty or fall back to baseline; do not present it as current.

- If no update exists, show “No recent update” and run only a labelled schedule-based estimate or demo scenario.

- Every API response includes source_type, source_name, observed_at, retrieved_at and freshness_status.

## 6. Prediction engine

### 6.1 Prediction interface

```text
predict_section(context) -> {
  runtime_p10_minutes, runtime_p50_minutes, runtime_p90_minutes,
  method: "BASELINE" | "LIGHTGBM_QUANTILE",
  model_version, feature_summary, warnings[]
}
```

### 6.2 Baseline predictor (mandatory)

For each remaining section, use the scheduled section runtime or a historical median runtime if a validated fixture is available. Add the known delay at the last observed station and propagate it through section runtime and dwell-time estimates. Clamp output to sensible bounds derived from the fixture and reject negative or impossible durations. The baseline must run without network access to third-party sources.

### 6.3 LightGBM quantile predictor (target)

Train three LightGBM models (or three quantile configurations) for q=0.10, q=0.50 and q=0.90. Predict section runtime in minutes. Potential features, subject to dataset availability, include train/service category, section identifier, scheduled section runtime, departure hour, day of week, month/season, current delay, prior-section delay trend, dwell time and a verified or simulated disruption indicator. Do not include fields that leak the target or future observations.

Train/validation/test splits must be grouped by journey or chronological date to reduce leakage. Report MAE for the median forecast, pinball loss for each quantile, and empirical interval coverage for the P10-P90 band. If the dataset is too small or labels unreliable, keep the baseline active and label the ML model experimental.

### 6.4 Delay propagation

For each remaining section i, calculate predicted departure from the current station, predict runtime, then derive the next arrival. At intermediate stops, add predicted dwell time before the next segment. When a newer observed update arrives, anchor the next forecast to that observation rather than continuing to propagate an obsolete estimate.

```text
departure_i = arrival_i + predicted_dwell_i
arrival_(i+1) = departure_i + predicted_runtime_i
delay_(i+1) = arrival_(i+1) - scheduled_arrival_(i+1)
```

Recovery is represented when the modelled downstream runtime/dwell produces a smaller schedule deviation than the prior station; delay persistence or growth is represented when deviation remains or increases. Do not invent a fixed “recovery rate” unless it is learned from data and validated.

### 6.5 Arrival quantiles

Do not obtain a route-level P10/P50/P90 by simply adding the P10/P50/P90 values of each segment; quantiles of sums are not generally equal to sums of quantiles. For the MVP, run route-level Monte Carlo samples: sample each section runtime from a distribution approximated by its predicted quantiles (or bootstrap held-out residuals), propagate each sampled journey through all remaining sections, then calculate P10/P50/P90 from the resulting total-arrival samples. State the independence assumption if section samples are independent; use grouped journey residuals when reliable data is available. Enforce P10 <= P50 <= P90 in the returned result. Keep forecast horizon and model version in the output.

## 7. Connection-risk engine

Input: predicted arrival quantiles for the incoming train, connecting train departure time D, minimum transfer time M, and current time. M should be user-provided or sourced from a validated station configuration. If unavailable, request a user estimate and mark it USER_CONFIGURED.

| Condition | Risk band | Interpretation |
| --- | --- | --- |
| D <= now | DEPARTED | Connection departure has passed. |
| P90 + M <= D | SAFE | The upper forecast quantile still leaves transfer time. |
| P50 + M <= D < P90 + M | AT_RISK | Median case fits; slower part of forecast interval may miss. |
| P50 + M > D | HIGH_RISK | Median forecast does not leave configured transfer time. |

Do not translate the bands into exact miss probabilities unless a calibration dataset is available. Alternative services can be suggested only from a timetable fixture or trusted provider; include the source and timestamp for each candidate.

## 8. API specification

| Method / route | Purpose | Request / response summary |
| --- | --- | --- |
| GET /health | Health check. | Returns status, app version and dependency status. |
| POST /v1/journeys/plan | Create journey and calculate prediction. | Request: trip legs, current update or scenario, transfer time. Response: journey_id, arrival quantiles, risk band, provenance, explanation. |
| GET /v1/journeys/{journey_id} | Load a saved journey. | Returns latest prediction and journey metadata. |
| POST /v1/journeys/{journey_id}/simulate | Apply a demo scenario. | Request: delay_minutes, disruption_factor or preset ID. Response: revised forecast with SIMULATED provenance. |
| POST /v1/journeys/{journey_id}/alerts | Subscribe to updates. | Request: destination/channel/threshold. Response: subscription state and confirmation. |
| GET /v1/trains/{train_id}/updates | Read normalized updates. | Returns updates with source_type, observed_at, retrieved_at and freshness. |
| GET /v1/stations/{station_code}/transfer-config | Read transfer configuration. | Returns source and confidence; user-configured fallback when no trusted value exists. |

### 8.1 Example plan request

```json
{
  "train_id": "DEMO-101",
  "origin_station": "HYB",
  "destination_station": "VSKP",
  "journey_date": "2026-12-18",
  "connection": {
    "departure_at": "2026-12-18T18:45:00+05:30",
    "minimum_transfer_minutes": 25,
    "transfer_source": "USER_CONFIGURED"
  },
  "scenario": {"mode": "SIMULATED", "initial_delay_minutes": 35}
}
```

### 8.2 Example plan response

```json
{
  "journey_id": "jr_abc123",
  "status": "PREDICTED",
  "source": {"type": "SIMULATED", "observed_at": null, "freshness": "NOT_APPLICABLE"},
  "arrival": {"p10": "2026-12-18T18:02:00+05:30",
              "p50": "2026-12-18T18:18:00+05:30",
              "p90": "2026-12-18T18:41:00+05:30"},
  "connection": {"risk_band": "AT_RISK", "minimum_transfer_minutes": 25,
                 "transfer_source": "USER_CONFIGURED"},
  "method": "BASELINE", "warnings": ["SIMULATED_INPUT"]
}
```

## 9. DynamoDB data model

Use a single-table pattern for the MVP or separate tables if the team is faster with a simpler schema. Do not build a complex data lake. Recommended single-table keys:

| Entity | PK | SK | Important attributes |
| --- | --- | --- | --- |
| Journey | JOURNEY#{journey_id} | META | created_at, user/session token, route, journey_date, status |
| Prediction run | JOURNEY#{journey_id} | PREDICTION#{timestamp} | P10/P50/P90, method, model_version, source_type, warnings |
| Train update | TRAIN#{train_id} | UPDATE#{observed_at} | station, delay, source, retrieved_at, quality_flags |
| Alert | JOURNEY#{journey_id} | ALERT#{alert_id} | destination, threshold, enabled, last_sent_at |

Keep personally identifying data out of the MVP. A random session token is sufficient to retrieve a demo journey. Add TTL only for short-lived simulated sessions if needed.

## 10. AWS deployment and security

| AWS component | Implementation requirement | Evidence in demo |
| --- | --- | --- |
| Amplify or S3/CloudFront | Host the React build over HTTPS. Choose one and deploy early. | Open the deployed frontend URL. |
| API Gateway | Expose HTTPS routes to Lambda; configure CORS only for the frontend origin. | Network request reaches the AWS endpoint. |
| Lambda | Run FastAPI/Mangum or thin handlers; package only required dependencies. | CloudWatch log for a prediction request. |
| DynamoDB | Persist journey and prediction run. | Reload a journey using its ID. |
| S3 | Store versioned model artefact and static scenario fixture. | Show model/fixture object path or deployment configuration. |
| EventBridge | Trigger a scheduled reevaluation for active demo journeys if implemented. | Show rule and target / resulting log. |
| SNS | Send opt-in demo notification to a verified endpoint. | Show test delivery or subscription confirmation. |
| CloudWatch | Capture request IDs, errors and latency. Never log secrets. | Show relevant invocation log. |

- Use IAM roles with least privilege. Do not put AWS access keys in source code, frontend environment variables or Antigravity prompts.

- Keep API keys and provider credentials in environment variables or AWS Secrets Manager/Parameter Store; do not commit secrets.

- Configure CORS narrowly; validate input sizes and allowed train/station identifiers; add basic rate limiting if practical.

- Use CloudWatch logs without passenger personal data. Include a request/correlation ID for debugging.

- Check AWS Free Tier / credits and remove unused resources after the event to avoid surprise costs.

## 11. Frontend contract and state handling

The UI must distinguish loading, empty, stale, error and success states. Each prediction card reads only the API response; frontend must not independently recalculate the risk band. Dates are rendered in the passenger’s local timezone with the timezone shown in detailed views.

- Use generated TypeScript types or a shared openapi.json contract where possible.

- Never display an ETA without a source badge and observed/retrieved timestamp context.

- Charts must label scheduled vs predicted times and P10/P50/P90 clearly; do not imply precision beyond the input data.

- On API failure, show a clear retry message; do not silently replace a failed live response with synthetic data.

## 12. Testing strategy

| Test layer | Minimum checks |
| --- | --- |
| Unit - propagation | One stop, multiple stops, observed-update re-anchor, dwell handling, monotonic quantiles. |
| Unit - connection risk | SAFE, AT_RISK, HIGH_RISK, DEPARTED and equality boundaries. |
| Unit - provenance | LIVE/HISTORICAL/SIMULATED label preserved through every response; stale flag retained. |
| API contract | Valid request, missing fields, malformed timestamps, unknown train, provider timeout. |
| Model | Chronological/group split; MAE, pinball loss, interval coverage; compare to baseline. |
| Integration | Frontend -> API Gateway -> Lambda -> DynamoDB; reload saved journey. |
| AWS | Check permissions, CORS, logs, SNS test delivery and deployment URL. |
| Demo regression | Run the same scripted scenario twice and confirm stable, reproducible output. |

## 13. Repository structure and delivery conventions

```text
raileta/
  frontend/                 # React + TypeScript
    src/components/
    src/pages/
    src/api/
  backend/
    app/api/                 # FastAPI routes
    app/schemas/             # Pydantic request/response models
    app/services/            # journey, risk, propagation
    app/data/                # provider adapters and fixtures
    app/ml/                  # baseline, training, inference
    tests/
  infra/                     # SAM/CDK or deployment config
  docs/                      # architecture, API and demo notes
  README.md
```

Branch convention: feature/<issue>-<short-name>. Require a passing local test and one reviewer before merging. Avoid simultaneous edits to the same API schema or shared UI component. Commit small, working slices.

## 14. Definition of done

- Primary journey works end-to-end on the deployed URL; prediction output includes ordered P10/P50/P90 or a labelled baseline range, method and provenance.

- Connection-risk boundaries are unit-tested; stale and simulated data are handled transparently.

- Journey and prediction persist in DynamoDB; any claimed alert or scheduled workflow is demonstrated.

- No secrets are committed; README covers setup, deployment, architecture, data limitations and AI tool disclosure.

- Demo video is under three minutes and visibly demonstrates AWS integration.

## Reference links

- Winter Hacks 2026 brief, schedule, judging criteria and submission requirements: https://www.wemakedevs.org/aws/winter

- Bharat Builds Tour rules (last updated 16 December 2026): https://www.wemakedevs.org/aws/rules

- AWS Lambda documentation: https://docs.aws.amazon.com/lambda/

- Amazon API Gateway documentation: https://docs.aws.amazon.com/apigateway/

- Amazon DynamoDB documentation: https://docs.aws.amazon.com/dynamodb/

- Amazon EventBridge documentation: https://docs.aws.amazon.com/eventbridge/

- Amazon Simple Notification Service documentation: https://docs.aws.amazon.com/sns/

- LightGBM documentation: https://lightgbm.readthedocs.io/
