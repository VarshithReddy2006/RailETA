# RAILETA — Four-Day Execution Plan

*Phase-wise work breakdown for four members using Antigravity Pro*

| Field | Value |
|---|---|
| **Project** | RAILETA - Intelligent Railway Delay Prediction and Journey Risk Management |
| **Event** | Winter Hacks 2026 \| WeMakeDevs x AWS Builder Center |
| **Team** | Varshith, Shashank, Trishank, Bhanu |
| **Version** | v1.0 \| 17 December 2026 |

**Core promise**

Predict how railway delays may evolve, show the uncertainty honestly, and help passengers understand whether a connection is still feasible.

Planning documents only. The working implementation, repository history and demo must reflect work created within the hackathon window.

## 1. Team roles and ownership

| Member | Primary role | Accountable ownership | Support area |
| --- | --- | --- | --- |
| Varshith | Frontend lead | React UI, journey setup, prediction dashboard, risk visuals and responsive QA. | API contract feedback; demo UI polish. |
| Shashank | Backend / ML lead | FastAPI contract, ETA engine, delay propagation, LightGBM/baseline, explanations and model validation. | Backend review; test strategy. |
| Trishank | Backend / data lead | Data adapters, canonical railway schema, scenario fixtures, connection risk, alternatives and notification logic. | DynamoDB data mapping; integration tests. |
| Bhanu | Full-stack / cloud integration | AWS account/infrastructure, API deployment, frontend-backend integration, persistence and release pipeline. | Frontend integration and backend glue code. |

> Ownership rule
> One accountable owner per block. Helpers can contribute, but the owner is responsible for merging, testing and reporting completion. Bhanu is the integration owner; Shashank owns the canonical backend contract and prediction path.

## 2. Four-day delivery strategy

| Day / phase | Outcome by end of day | Must be demonstrable |
| --- | --- | --- |
| Day 1 - Foundation | Repo, contract, frontend skeleton, API skeleton, cloud skeleton and scenario data agreed. | Frontend opens; health endpoint works; AWS deployment path is proven. |
| Day 2 - Prediction core | ETA baseline, delay propagation, connection risk and API integration work. | User submits a journey and receives a prediction from the integrated system. |
| Day 3 - Product completion | Result dashboard, explanations, scenario mode, persistence and alert path integrated. | Complete primary journey including a connection turning risky after a simulated delay. |
| Day 4 - Stabilize and submit | Tests, deployed build, README, architecture proof, demo video and submission. | Public URL, public repo, YouTube video under 3 minutes and final write-up. |

## 3. Phase 0 - Team setup and contract freeze (Day 1)

Time box: first 90-120 minutes. The goal is to remove ambiguity before parallel implementation.

| Block | Owner | Work items | Exit criteria |
| --- | --- | --- | --- |
| 0A - Repo and rules | Bhanu | Create fresh public repo after event start; add README skeleton, license decision, .gitignore, branch protection if practical; check each member registration/student verification. | Repository history begins during the event; four members have access. |
| 0B - Product scope | All; Shashank facilitates | Agree P0 only: journey input, provenance, ETA range, connection risk, explanation and AWS persistence. Freeze P1 list. | No competing feature interpretation. |
| 0C - API contract | Shashank + Trishank | Agree Pydantic request/response models, timestamp format, error envelope and risk-band enum. | OpenAPI schema or JSON examples committed. |
| 0D - UI wireframe | Varshith + Bhanu | Agree landing, result and scenario screens; define loading/error/empty/stale states. | Component list and page skeleton agreed. |
| 0E - AWS proof | Bhanu | Select one hosting path; create minimum deployable API/health endpoint and verify credentials/IAM role. | Public or team-accessible cloud URL responds. |

## 4. Day 1 - Foundation and parallel scaffolding (17 Dec)

| Member | Block A - Build | Block B - Integrate | Day 1 deliverable |
| --- | --- | --- | --- |
| Varshith | Create React + TypeScript app; routing/layout; journey form; shared design tokens and components. | Wire form validation and loading/error/empty states to mocked typed response. | Frontend skeleton and usable journey input screen. |
| Shashank | Create FastAPI app; health route; Pydantic request/response models; predictor interface and baseline runtime logic. | Publish OpenAPI schema/example response; add unit tests for base calculations. | Backend skeleton and baseline predictor callable locally. |
| Trishank | Define canonical train update and timetable fixture format; build CSV/JSON loader and simulator adapter. | Implement delay-propagation inputs and connection-risk pure function with tests. | Data fixture and tested connection-risk function. |
| Bhanu | Create AWS deployment skeleton (SAM/CDK or chosen template); configure API Gateway/Lambda and frontend hosting path. | Connect frontend environment config to deployed health route; write deployment instructions. | AWS health endpoint and frontend deployment pipeline proven. |

### Day 1 checkpoints

- By 10:30 IST: request/response schema and risk-band vocabulary frozen.

- By 14:00 IST: all four modules run locally; no member is blocked by missing repository access.

- By 18:00 IST: AWS health endpoint deployed; React app calls the endpoint or a controlled mock.

- By 21:00 IST: merge a vertical skeleton; write down blockers and cut non-P0 scope.

## 5. Day 2 - Prediction and connection intelligence (18 Dec)

| Member | Block A - Core implementation | Block B - Integrate / validate | Day 2 deliverable |
| --- | --- | --- | --- |
| Varshith | Build result dashboard: arrival range, station timeline, source badge, connection status and transfer buffer. | Consume the real API response; add skeleton, no-data, stale and error states. | Result view renders integrated backend output. |
| Shashank | Implement section runtime predictor baseline; train LightGBM quantile models only if dataset and time support; propagate P10/P50/P90. | Compare model with baseline on held-out data; return method/model version/warnings; add tests. | ETA endpoint returns ordered quantiles and prediction method. |
| Trishank | Complete data normalizer and scenario adapter; implement connection risk and alternative-service selector over trusted fixture. | Add boundary tests for all risk bands, stale inputs and missing transfer time. | Risk response and alternatives work from canonical data. |
| Bhanu | Implement journey persistence in DynamoDB; load and save prediction runs; wire environment variables and IAM. | Connect UI -> API Gateway -> Lambda -> DynamoDB; resolve CORS and serialization. | Integrated user flow persists and reloads a journey. |

### Day 2 checkpoints

- By 12:00 IST: API contract stable; backend response can be consumed without frontend-specific transformations.

- By 17:00 IST: complete journey creates a P50 estimate and connection band from the deployed API.

- By 21:00 IST: run at least three scripted scenarios: no delay, moderate delay, severe delay.

## 6. Day 3 - Explanations, alerts and product finish (19 Dec)

| Member | Block A - Product completion | Block B - Full integration | Day 3 deliverable |
| --- | --- | --- | --- |
| Varshith | Add result details: P10/P50/P90 visualization, scheduled-vs-predicted view, risk reasoning and mobile layout. | Add scenario controls and stable empty/loading/error states; align text with backend semantics. | Demo-ready frontend with clear provenance and explanation. |
| Shashank | Add model explanation: top feature contributions if supported; otherwise transparent rule-based drivers. Add model metrics and inference fallback. | Run API/model regression tests; handle quantile crossing, missing data and model-load failure. | Explainable forecast with tested fallback path. |
| Trishank | Implement optional alternative service result and alert subscription; create EventBridge-triggered refresh only if core path is stable. | Wire SNS test notification and verify data freshness/stale behaviour. | At least one working alert path or an explicitly deferred alert feature. |
| Bhanu | Deploy candidate release; configure S3 model/fixture path; ensure CloudWatch logs and request IDs. | Run full journey on deployed URL; inspect IAM, CORS and DynamoDB persistence. | Release candidate with visible AWS evidence. |

### Day 3 checkpoints

- By 13:00 IST: feature complete for P0; no new foundational refactors.

- By 18:00 IST: deployed candidate passes one end-to-end scenario; AWS services used are visible and verifiable.

- By 21:00 IST: feature freeze. Only bugs, copy corrections and demo reliability fixes after this point.

## 7. Day 4 - Hardening, demo and submission (20 Dec)

| Member | Block A - Stabilize | Block B - Submission | Final accountability |
| --- | --- | --- | --- |
| Varshith | Responsive QA; fix visual regressions; verify badges, timestamps, chart labels, empty/error/loading states. | Capture clean UI flow and provide demo narration/screens to Bhanu. | Frontend quality and user experience. |
| Shashank | Validate quantile order, baseline fallback, latency and metrics; ensure claims match measured results. | Write model/method section and limitations for README/write-up. | Prediction correctness and technical claims. |
| Trishank | Run test matrix: source labels, stale data, all risk boundaries, alternative list and notification. | Write data-source notes, scenario definitions and limitations. | Data integrity and risk-engine correctness. |
| Bhanu | Freeze deployment, verify public URL, repo permissions, AWS proof and clean logs. | Record/edit video under 3 minutes, check link signed-out, submit before midnight with buffer. | Release, demo and final submission. |

### Day 4 hard deadlines

| Target time (IST) | Gate |
| --- | --- |
| 08:30 | Team stand-up; list only release-blocking defects. |
| 11:00 | Code freeze candidate; all P0 tests green. |
| 14:00 | No new features. Final deployed build and README content complete. |
| 17:00 | Record the complete demo; if recording fails, use the stable fallback scenario. |
| 20:00 | Public repo/write-up/video links checked from a signed-out browser. |
| 22:00 | Submit; retain two-hour buffer before the midnight deadline. |

## 8. Dependency map and integration agreements

| Dependency | Contract / rule | Owner |
| --- | --- | --- |
| Frontend -> API | Frontend consumes OpenAPI/Pydantic contract; no private field renaming or risk recomputation. | Shashank |
| Data adapter -> predictor | Adapter emits normalized update with source_type, observed_at, retrieved_at and quality_flags. | Trishank |
| Predictor -> risk engine | Predictor returns ordered arrival quantiles with method/version/warnings. | Shashank |
| Risk engine -> frontend | Return enum + thresholds + human-readable reason; do not return uncalibrated probability. | Trishank |
| Backend -> AWS | Use environment variables/roles; never put credentials into browser or repository. | Bhanu |
| Release -> demo | A deployed URL and stable scripted dataset/scenario are frozen before recording. | Bhanu |

## 9. GitHub and Antigravity Pro operating rules

### 9.1 Repository workflow

1. Bhanu creates the fresh repository and adds the four members. Everyone clones the same repository and uses the same default branch.

2. Each member works on a short-lived feature branch and opens a pull request with scope, files changed, test result and screenshot/log where useful.

3. One person owns each shared contract file. Changes to API schemas are coordinated by Shashank; changes to data schemas are coordinated by Trishank.

4. Never commit .env files, AWS keys, credentials, personal data or private provider tokens. Add .env.example with placeholders.

5. Use small commits. Merge working vertical slices at the checkpoints; avoid a large final-day merge.

### 9.2 Antigravity Pro workflow for each member

- Plan before editing: Ask Antigravity to inspect the relevant files and propose a plan limited to the assigned block. Approve the plan before large edits.

- Constrain the context: Give it the PRD/TRD section, API schema and relevant folder only. State the member’s ownership boundaries and files that must not be changed.

- Implement in small slices: One route, component, test or adapter at a time. Ask for tests alongside implementation.

- Review every diff: Check logic, security, timestamps, edge cases, dependency additions and whether it silently invents data or API fields.

- Run and verify: Run formatter, unit tests, frontend build or backend checks locally. Inspect the browser output and logs rather than trusting generated code.

- Disclose AI usage: List Antigravity Pro and any other AI coding assistants in the submission write-up, as required by the event rules.

> Concurrency guardrail
> Do not ask multiple agents or team members to edit the same API schema, app entrypoint, shared component or deployment file at the same time. Assign one owner, ask others to open focused PRs, and merge sequentially.

## 10. Per-member Antigravity task prompts

### Varshith - Frontend

```text
You own frontend UI only. Read the PRD screens and the committed API contract.
Implement the assigned React + TypeScript page/components in frontend/.
Do not invent backend fields or recalculate connection risk in the UI.
Include loading, error, stale-data and simulated-data states. Add a concise test
or manual verification steps. Do not edit infra/ or backend/ without coordination.
```

### Shashank - Backend / ML

```text
You own FastAPI schemas, ETA prediction and delay propagation. Read the TRD.
Implement the baseline first, then LightGBM quantiles only if the available data
passes basic quality checks. Return P10/P50/P90, method, model version, warnings
and provenance. Add tests for multi-section propagation and quantile ordering.
Do not change the agreed API contract without notifying the team.
```

### Trishank - Backend / Data

```text
You own data adapters, canonical update normalization, scenario fixtures,
connection-risk logic and alternative-service selection. Preserve source_type,
observed_at and retrieved_at through every function. Add unit tests for every
risk boundary and stale/missing data. Do not claim simulated data is live.
```

### Bhanu - Full Stack / Cloud

```text
You own fresh repo setup, AWS infrastructure, deployment and frontend-backend
integration. Deploy a minimal health endpoint first. Then connect API Gateway,
Lambda, DynamoDB and the chosen frontend host. Use IAM roles and environment
configuration; never commit keys. Keep a repeatable deployment guide and verify
the live endpoint before each release.
```

## 11. Risk register and contingency decisions

| Risk | Impact | Mitigation / cut line |
| --- | --- | --- |
| No dependable live railway API | Cannot show actual current running status. | Use labelled historical/simulated fixture and focus on prediction logic; no false live claim. |
| Dataset too small or poor quality | LightGBM may not outperform baseline. | Ship baseline; train model as experimental; report honest metrics and limitations. |
| AWS deployment blocks development | No cloud evidence near deadline. | Deploy health endpoint on Day 1; keep local dev working; Bhanu owns deployment. |
| Lambda package/model too large | Cold starts or import failures. | Keep inference dependency set small; use baseline in Lambda if needed; load model artefact from S3 only after smoke test. |
| Integration conflicts | Late merge failures. | Freeze API contract; one owner per shared file; daily integration windows. |
| Feature overload | No complete user flow. | P0 first; cut alternative-service ranking, scheduled alerts, auth and complex maps before core ETA/risk. |
| Demo instability | Judges cannot see claimed features. | Use fixed reproducible scenario; record early; test public links signed out. |

## 12. MVP cutline

Must ship: journey form, source provenance, baseline/ML ETA range, delay propagation for at least one downstream segment, connection risk band, explanation, deployed AWS API, persisted journey, reproducible demo scenario and short demo video.

Ship only if core is stable: LightGBM quantile inference, alternative train ranking, SNS notification, EventBridge refresh, SHAP chart and journey history.

Do not attempt in this hackathon: user accounts, ticket booking, payments, nationwide live status, platform transfer maps, native mobile app, multi-agent autonomous routing or railway control integration.

## 13. Final submission checklist

- [ ] Fresh repository created after the event clock started; commit history reflects hackathon work.

- [ ] Public repository includes setup steps, architecture, data provenance, limitations, deployment and AI tools used.

- [ ] No credentials, secrets or personal data committed.

- [ ] Frontend is deployed and the link works in a signed-out browser.

- [ ] AWS is genuinely used and visibly demonstrated in the video.

- [ ] One reproducible journey scenario works end-to-end.

- [ ] Prediction quantiles are ordered and risk boundaries are tested.

- [ ] Simulated data is clearly labelled throughout the app and video.

- [ ] Demo video is on YouTube, public or unlisted, and under three minutes.

- [ ] Write-up explains problem, solution, technical build, AWS role and limitations.

- [ ] Submit by 22:00 IST on 20 December 2026 to keep a two-hour buffer before midnight.

## Reference links

- Winter Hacks brief, schedule and judging criteria: https://www.wemakedevs.org/aws/winter

- Bharat Builds Tour rules (updated 16 December 2026): https://www.wemakedevs.org/aws/rules
