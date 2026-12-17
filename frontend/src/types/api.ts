export type SourceType = 'LIVE' | 'HISTORICAL' | 'SIMULATED';

export type FreshnessStatus = 'FRESH' | 'STALE' | 'UNAVAILABLE' | 'NOT_APPLICABLE';

export type RiskBand = 'SAFE' | 'AT_RISK' | 'HIGH_RISK' | 'DEPARTED';

export type PredictionMethod = 'BASELINE' | 'LIGHTGBM_QUANTILE';

export type TransferSource = 'STATION_CONFIG' | 'USER_CONFIGURED';

export type ScenarioPresetId = 'clear' | 'moderate_delay' | 'winter_fog' | 'severe_fog';

export interface ConnectionInput {
  departure_at: string; // ISO-8601 with timezone
  minimum_transfer_minutes: number;
  transfer_source: TransferSource;
}

export interface ScenarioInput {
  mode: 'SIMULATED' | 'LIVE';
  preset_id?: ScenarioPresetId;
  initial_delay_minutes: number;
  disruption_factor?: number;
  simulate_stale?: boolean;
}

export interface JourneyPlanRequest {
  train_id: string;
  origin_station: string;
  destination_station: string;
  journey_date: string; // YYYY-MM-DD
  connection?: ConnectionInput;
  scenario?: ScenarioInput;
}

export interface SimulateRequest {
  preset_id?: ScenarioPresetId;
  delay_minutes: number;
  disruption_factor?: number;
  simulate_stale?: boolean;
}

export interface SourceProvenance {
  type: SourceType;
  name: string;
  observed_at: string | null;
  retrieved_at: string;
  freshness: FreshnessStatus;
  age_minutes?: number | null;
}

export interface ArrivalQuantiles {
  scheduled_at: string;
  p10: string;
  p50: string;
  p90: string;
}

export interface StationPropagation {
  station_code: string;
  station_name: string;
  scheduled_arrival: string;
  predicted_p10: string;
  predicted_p50: string;
  predicted_p90: string;
  dwell_minutes: number;
  delay_minutes_p50: number;
  is_disrupted?: boolean;
  lat?: number;
  lng?: number;
  is_major_stop?: boolean;
}

export interface ConnectionAssessment {
  risk_band: RiskBand;
  departure_at: string;
  minimum_transfer_minutes: number;
  transfer_source: TransferSource;
  buffer_p50_minutes: number;
  buffer_p90_minutes: number;
  reason: string;
}

export interface AlternativeService {
  train_id: string;
  train_name: string;
  departure_at: string;
  buffer_after_p90_minutes: number;
  source_name: string;
  retrieved_at: string;
}

export interface ExplanationDriver {
  factor: string;
  impact_label: string;
  description: string;
}

export interface JourneyPlanResponse {
  journey_id: string;
  train_id: string;
  origin_station: string;
  destination_station: string;
  journey_date: string;
  status: 'PREDICTED';
  source: SourceProvenance;
  arrival: ArrivalQuantiles;
  sections: StationPropagation[];
  connection: ConnectionAssessment | null;
  alternatives: AlternativeService[];
  drivers: ExplanationDriver[];
  method: PredictionMethod;
  model_version: string;
  warnings: string[];
}

export interface AlertSubscriptionRequest {
  destination: string;
  channel: 'EMAIL';
  threshold: 'AT_RISK' | 'HIGH_RISK';
}

export interface AlertSubscriptionResponse {
  alert_id: string;
  journey_id: string;
  status: 'SUBSCRIBED' | 'PENDING_CONFIRMATION';
  destination: string;
  channel: 'EMAIL';
  threshold: 'AT_RISK' | 'HIGH_RISK';
  notice: string;
}

export interface HealthResponse {
  status: 'ok' | 'degraded';
  version: string;
  environment: string;
}

export interface ErrorEnvelope {
  error: {
    code: string;
    message: string;
    request_id?: string;
  };
}
