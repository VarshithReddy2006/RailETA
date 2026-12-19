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
  apply_corridor_weather?: boolean;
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
  scenario_source?: 'DEFAULT' | 'ADMIN_BROADCAST' | 'USER';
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

export type PaceStatus = 'FAST' | 'NORMAL' | 'SLOW' | 'FOG_CRAWL';

export interface AdminWeatherConfig {
  preset_id: ScenarioPresetId;
  initial_delay_minutes: number;
  disruption_factor: number;
  simulate_stale: boolean;
  weather_summary: string;
  visibility_km: number;
  temperature_c: number;
  updated_at: string;
}

export interface AdminWeatherUpdateRequest {
  preset_id: ScenarioPresetId;
  initial_delay_minutes: number;
  disruption_factor?: number;
  simulate_stale?: boolean;
  weather_summary?: string;
  visibility_km?: number;
  temperature_c?: number;
}

export interface FleetStopInput {
  station_code: string;
  station_name: string;
  lat: number;
  lng: number;
  scheduled_arrival_hhmm: string | null;
  scheduled_departure_hhmm: string | null;
  day_offset: number;
  dwell_minutes: number;
  is_fog_corridor: boolean;
}

export interface FleetTrainCreateRequest {
  train_id: string;
  train_name: string;
  origin_station: string;
  destination_station: string;
  scheduled_speed_kmh: number;
  initial_delay_minutes: number;
  starting_progress_pct: number;
  connection_cutoff_hhmm?: string | null;
  min_transfer_minutes: number;
  stops: FleetStopInput[];
  overwrite?: boolean;
}

export interface FleetTrainStatus {
  train_id: string;
  train_name: string;
  train_type: string;
  origin_station: string;
  destination_station: string;
  route_label: string;
  current_lat: number;
  current_lng: number;
  current_station_code: string;
  current_station_name: string;
  next_station_code: string;
  next_station_name: string;
  current_segment: string;
  progress_pct: number;
  speed_kmh: number;
  scheduled_speed_kmh: number;
  speed_delta_pct: number;
  pace_status: PaceStatus;
  delay_minutes_p50: number;
  scheduled_arrival: string;
  eta_p10: string;
  eta_p50: string;
  eta_p90: string;
  risk_band: RiskBand;
  connection_is_demo?: boolean;
  is_in_fog_zone: boolean;
  is_custom: boolean;
  drivers: ExplanationDriver[];
  sections: StationPropagation[];
}

export interface AdminFleetSummary {
  total_trains: number;
  moving_slow_count: number;
  threatened_connections_count: number;
}

export interface AdminFleetResponse {
  status: 'OK';
  source_type: 'SIMULATED';
  generated_at: string;
  weather: AdminWeatherConfig;
  summary: AdminFleetSummary;
  trains: FleetTrainStatus[];
}

export type VoiceIntent =
  | 'train_status'
  | 'train_delay'
  | 'connection_risk'
  | 'alternatives'
  | 'unknown';

export interface VoiceQueryResponse {
  transcript: string;
  language_code: string | null;
  intent: VoiceIntent;
  answer_text: string;
  audio_base64: string | null;
  audio_mime_type: string | null;
  journey_id: string | null;
  train_id: string | null;
  data_source: SourceType | null;
  warnings: string[];
}