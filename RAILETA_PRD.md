# RAILETA — Product Requirements Document

*Intelligent Railway Delay Prediction and Journey Risk Management*

| Field | Value |
|---|---|
| **Project** | RAILETA - Intelligent Railway Delay Prediction and Journey Risk Management |
| **Event** | Winter Hacks 2026 \| WeMakeDevs x AWS Builder Center |
| **Team** | Varshith, Bhanu, Trishank, Shashank |
| **Version** | v1.0 \| 17 December 2026 |

**Core promise**

Predict how railway delays may evolve, show the uncertainty honestly, and help passengers understand whether a connection is still feasible.

Planning documents only. The working implementation, repository history and demo must reflect work created within the hackathon window.

## 1. Executive summary

RailETA is a passenger-focused railway journey intelligence application. It predicts how a train’s delay may evolve over the remaining route, communicates an arrival-time range rather than a single falsely precise timestamp, and evaluates whether a passenger can make a planned connecting train. It can recommend a later feasible connection when timetable data is available.

The Winter Hacks MVP focuses on one demonstrable journey: a passenger enters an origin, destination and optional connecting leg; the system ingests an observed or clearly simulated running update; RailETA calculates a P10/P50/P90 arrival window, explains the main drivers, and shows a connection-risk band.

> Product positioning
> RailETA is a predictive decision-support layer. It does not replace NTES, railway control systems, official train operations, ticketing, or station staff. It does not guarantee that a train will arrive at a particular time.

## 2. Problem statement

Passengers commonly plan journeys using scheduled times or the latest reported train status. A train’s present delay does not by itself tell a passenger how late it may be at a downstream station. Delay can persist, grow, or partially recover across subsequent sections, and station dwell time can further shift the arrival estimate. A passenger with a connection must also account for transfer time and uncertainty, not merely compare one predicted arrival timestamp with the next train’s departure.

The problem is amplified when updates are delayed, incomplete or inconsistent. A passenger may have to make a time-sensitive decision without knowing how fresh the data is or how uncertain the prediction is.

## 3. Target users and jobs to be done

| User | Need / job to be done | Value delivered |
| --- | --- | --- |
| Intercity passenger | Know when the train is likely to reach my station. | A forecast range, confidence context and data freshness. |
| Passenger with a connection | Know whether the transfer is still feasible. | A risk band based on arrival uncertainty and minimum transfer time. |
| Family member / trip coordinator | Understand whether a traveller’s arrival plan has changed. | A shareable journey summary and optional alerts. |
| Hackathon evaluator | See a working, explainable AWS-backed product. | A complete demo path with transparent data labels and architecture. |

## 4. Product goals and non-goals

### Goals (P0)

- Predict downstream arrival: Use the current observed delay plus predicted section runtimes and dwell times to estimate downstream arrival.

- Show uncertainty: Display P10, P50 and P90 arrival estimates or an explicitly labelled fallback interval.

- Assess connection feasibility: Compare the arrival distribution with the next train departure and a configurable minimum transfer time.

- Explain the result: Show key contributing factors, data freshness and whether inputs are live, historical or simulated.

- Demonstrate AWS: Deploy the product on AWS and visibly exercise it in the demo.

### Non-goals for the four-day MVP

- Official train dispatching, signalling, routing or operational recommendations to railway staff.

- Guaranteed live Indian Railways / CRIS access. No private or unofficial endpoint should be assumed to exist.

- Nationwide coverage, every train class, all station platform layouts or real-time platform-change detection.

- Automated ticket booking, refunds, PNR access, payment collection or passenger identity verification.

- A statistically calibrated probability of missing a connection unless the team has enough labelled validation data to calibrate it.

## 5. Core user journey

1. Passenger chooses a train or enters a train identifier, origin, destination, journey date and current known running update.

2. Passenger adds an optional connecting train and supplies the connection departure time plus minimum transfer time. If unknown, the UI asks the passenger to choose a conservative estimate and labels it as user-provided.

3. RailETA checks the data source and timestamp. It clearly labels the input LIVE, HISTORICAL or SIMULATED.

4. The prediction engine estimates downstream arrival P10/P50/P90 and propagates delay through the remaining segments.

5. The connection engine produces SAFE, AT RISK or HIGH RISK based on quantile arrival times and transfer time.

6. The result screen explains the drivers, data freshness and recommended next action. If timetable data is available, it lists a feasible later connection; otherwise it asks the user to enter an alternative departure.

## 6. Functional requirements

| ID / priority | Requirement | Acceptance criteria |
| --- | --- | --- |
| FR-01 / P0 | Journey input | User can enter origin, destination, train identifier and date; invalid or missing fields are rejected with actionable errors. |
| FR-02 / P0 | Data provenance | Every status/update includes source_type and observed_at; UI never presents simulated values as live. |
| FR-03 / P0 | ETA forecast | API returns P10, P50 and P90 for at least one downstream station, with units and timezone. |
| FR-04 / P0 | Delay propagation | Forecast can step through multiple remaining route sections and display arrival estimates per selected station. |
| FR-05 / P0 | Connection risk | Risk band uses P50/P90 and minimum transfer time; all thresholds are explainable. |
| FR-06 / P0 | Explanation | UI shows at least three available drivers or rules plus the last update time and source label. |
| FR-07 / P0 | Scenario simulation | A demo scenario can vary initial delay and disruption context; results refresh and are marked SIMULATED. |
| FR-08 / P0 | AWS persistence | A created journey or prediction run is persisted in DynamoDB, and the deployed API is reachable through API Gateway. |
| FR-09 / P1 | Alternative connection | Show the next feasible listed service if a trusted timetable fixture contains one. |
| FR-10 / P1 | Alert subscription | User can request an alert; SNS delivery is demonstrated to a verified test endpoint or email subscription. |
| FR-11 / P1 | Journey history | User can reload a saved journey using its journey ID. |

## 7. User experience and screens

| Screen | Required elements |
| --- | --- |
| Landing / journey setup | Clear value proposition; train and station inputs; journey date; optional connection details; source-mode notice. |
| Journey dashboard | Train/route summary; last update timestamp; live/historical/simulated badge; predicted arrival range. |
| Prediction detail | P10/P50/P90 timeline; scheduled vs predicted comparison; section-by-section delay propagation. |
| Connection assessment | SAFE / AT RISK / HIGH RISK; transfer buffer; minimum transfer time; key reason; next feasible service if known. |
| Scenario lab | Preset fog/disruption scenarios and delay slider; scenario outputs visibly labelled as simulated. |
| Alert confirmation | Subscription state, delivery channel and clear notice that alerts depend on update availability. |

## 8. Risk-band definition

Let D be the connecting train’s scheduled departure time, M the minimum transfer time, and A10/A50/A90 the predicted arrival quantiles of the incoming train. These are decision bands, not calibrated probabilities:

| Band | Rule | Passenger-facing message |
| --- | --- | --- |
| SAFE | A90 + M <= D | Even the later P90 estimate leaves the configured transfer buffer. |
| AT RISK | A50 + M <= D < A90 + M | The median estimate fits, but the later-arrival range may miss the connection. |
| HIGH RISK | A50 + M > D | The median estimate does not leave the configured transfer time. |
| DEPARTED | D <= current time | The connecting departure time has passed; do not imply it is still catchable. |

> Important accuracy rule
> Do not label these bands as “87% chance” or similar unless a probability model is calibrated and validated on held-out journeys. A risk band is sufficient for the hackathon MVP.

## 9. Success metrics and acceptance targets

| Area | Hackathon success criterion |
| --- | --- |
| End-to-end | A user can submit a journey and receive a saved, explainable prediction from the deployed app. |
| Prediction output | P10/P50/P90 are ordered and internally consistent; timestamp, units and source provenance are visible. |
| Risk engine | Automated tests cover all risk bands, including exact boundary conditions. |
| Data integrity | Stale or missing updates are surfaced; simulated inputs are never shown as live. |
| AWS proof | Demo visibly shows deployed AWS API, stored journey/prediction and at least one other meaningful AWS service. |
| Usability | A first-time user can complete the primary flow without team explanation. |
| Submission | Public repository, write-up and YouTube demo under three minutes are ready before the deadline. |

## 10. Constraints, assumptions and risks

- Data access: No live railway API is assumed. A provider adapter will accept an approved API or CSV fixture if available; otherwise the system uses labelled historical or synthetic data.

- Transfer time: Station-specific minimum transfer times may be unavailable. Use a clearly disclosed user-configured fallback, not an invented station guarantee.

- Prediction quality: Training data may be insufficient for robust ML. A deterministic scheduled-runtime baseline remains available and must be identified as such.

- Model validity: Do not train or evaluate on duplicated/synthetic rows as though they were independent real journeys. Separate train/validation/test data by journey or date.

- Winter relevance: Fog or disruption is a scenario input in the MVP unless a verified weather source is integrated. Do not claim a live fog observation without provenance.

- Operational safety: The app is passenger decision support only. Users should verify with official railway sources and staff.

- Hackathon integrity: Start a fresh repository and implement the project during the event window. Reuse concepts and general knowledge, not the old SIH project/codebase as a submission.

## 11. Demo narrative (target: 2 minutes 30 seconds)

1. Open the deployed RailETA app and describe the passenger problem in one sentence.

2. Enter a journey with an optional connection and show that the input source is marked simulated or live as appropriate.

3. Run prediction and highlight P10/P50/P90, section delay evolution and data freshness.

4. Show a connection changing from SAFE to AT RISK or HIGH RISK after a delay scenario is applied.

5. Open the explanation panel and show the AWS-backed journey record / notification or event-triggered refresh.

6. Close with the differentiator: RailETA predicts downstream delay and communicates uncertainty rather than repeating the latest delay.

## Reference links

- Winter Hacks 2026 brief, schedule, judging criteria and submission requirements: https://www.wemakedevs.org/aws/winter

- Bharat Builds Tour rules (last updated 16 December 2026): https://www.wemakedevs.org/aws/rules

- AWS Lambda documentation: https://docs.aws.amazon.com/lambda/

- Amazon API Gateway documentation: https://docs.aws.amazon.com/apigateway/

- Amazon DynamoDB documentation: https://docs.aws.amazon.com/dynamodb/

- Amazon EventBridge documentation: https://docs.aws.amazon.com/eventbridge/

- Amazon Simple Notification Service documentation: https://docs.aws.amazon.com/sns/

- LightGBM documentation: https://lightgbm.readthedocs.io/
