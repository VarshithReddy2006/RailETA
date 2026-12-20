export type SourceType = 'LIVE' | 'CROWDSOURCED' | 'HISTORICAL' | 'SIMULATED';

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
  persist?: boolean;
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
  crossing_time_ist?: string | null;
  visibility_km?: number | null;
  temperature_c?: number | null;
  humidity_pct?: number | null;
  fog_level?: 'CLEAR' | 'MIST_RISK' | 'DENSE_FOG' | null;
  fog_label?: string | null;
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
  scenario_source?: 'DEFAULT' | 'ADMIN_BROADCAST' | 'GEO_WEATHER' | 'USER';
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
  | 'catch_up'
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
  awaiting?: 'missed_station' | null;
  warnings: string[];
}
export interface HourlyScheduleBucket {
  hour: number;
  label: string;
  departing_count: number;
  active_en_route_count: number;
}

export interface WeatherZoneItem {
  zone_id: string;
  zone_name: string;
  region: string;
  lat: number;
  lng: number;
  preset_id: ScenarioPresetId;
  visibility_km: number;
  temperature_c: number;
  weather_code: number;
  precipitation_mm: number;
  disruption_factor: number;
  delay_bias_minutes: number;
  summary: string;
}

export interface WeatherGridResponse {
  status: 'OK';
  source: string;
  synced_at: string;
  zones: WeatherZoneItem[];
}

export interface CongestionHotspotItem {
  section_key: string;
  from_station: string;
  to_station: string;
  from_name: string;
  to_name: string;
  midpoint_lat: number;
  midpoint_lng: number;
  overlapping_trains: number;
  train_ids: string[];
  min_headway_minutes: number;
  cascade_delay_minutes: number;
  severity: 'MODERATE' | 'SEVERE';
  weather_summary: string;
}

export interface LifecycleEventItem {
  train_id: string;
  train_name: string;
  station_code: string;
  time_hhmm: string;
  event: 'SPAWNED' | 'COMPLETED';
}

export interface NationalFleetTrainItem {
  train_id: string;
  train_name: string;
  train_type: string;
  days_mask: string;
  days_label: string;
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
  pace_status: PaceStatus;
  delay_minutes_p50: number;
  eta_next_stop_min: number;
  geo_weather_summary: string;
  geo_weather_preset: ScenarioPresetId;
  headway_gap_minutes: number | null;
  congestion_severity: 'NONE' | 'MODERATE' | 'SEVERE';
  risk_band: RiskBand;
  has_live_checkin: boolean;
  checkin_station_code?: string | null;
  is_newly_departed?: boolean;
  is_custom?: boolean;
  scheduled_departure_hhmm?: string;
  scheduled_arrival_hhmm?: string;
}

export interface NationalFleetSummary {
  total_timetable_trains: number;
  scheduled_today_count: number;
  active_now_count: number;
  departing_this_hour: number;
  shown_trains_count: number;
  moving_slow_count: number;
  congestion_hotspots_count: number;
  threatened_connections_count: number;
  active_checkin_count: number;
  newly_departed_count?: number;
  recently_completed_count?: number;
}

export interface NationalFleetResponse {
  status: 'OK';
  source_type: 'SCHEDULE_GEO_SIMULATION';
  weather_mode: 'LIVE_GRID' | 'ADMIN_OVERRIDE';
  reference_time_ist: string;
  weekday: string;
  summary: NationalFleetSummary;
  hourly_buckets: HourlyScheduleBucket[];
  weather_grid: WeatherGridResponse;
  congestion_hotspots: CongestionHotspotItem[];
  lifecycle_events?: LifecycleEventItem[];
  trains: NationalFleetTrainItem[];
}

export interface TrainCheckinRequest {
  station_code?: string;
  lat?: number;
  lng?: number;
  reported_delay_minutes: number;
  observed_at?: string;
}

export interface TrainCheckinResponse {
  status: 'RECORDED';
  train_id: string;
  snapped_station_code: string;
  snapped_station_name: string;
  snap_distance_km: number;
  reported_delay_minutes: number;
  observed_at: string;
  zone_weather_summary: string;
  privacy_note: string;
}

export interface JourneyCompareRequest {
  origin_station: string;
  destination_station: string;
  journey_date: string;
  limit?: number;
  selected_train_id?: string;
}

export interface TrainFogOption {
  train_id: string;
  train_name: string;
  train_type: string;
  origin_station: string;
  destination_station: string;
  departure_hhmm: string;
  arrival_hhmm: string;
  days_label: string;
  runs_on_date: boolean;
  fog_exposure_score: number;
  min_visibility_km: number;
  peak_fog_station: string;
  peak_fog_station_name: string;
  peak_fog_time_hhmm: string;
  peak_fog_summary: string;
  fog_risk_label: 'LOW FOG EXPOSURE' | 'MORNING/NIGHT MIST' | 'DENSE FOG RISK';
  recommended_delay_minutes: number;
  weather_source: string;
  is_best_pick: boolean;
}

export interface JourneyCompareResponse {
  status: 'OK';
  origin_station: string;
  destination_station: string;
  journey_date: string;
  trains: TrainFogOption[];
  note: string;
}

export interface HelplineChannelItem {
  id: string;
  name: string;
  number: string;
  dial_uri: string;
  email?: string | null;
  portal_url?: string | null;
  ivr_steps: string[];
  availability: string;
  category: string;
  description: string;
  last_verified: string;
  source_url: string;
}

export interface OfflineSmsCommand {
  id: string;
  label: string;
  command_text: string;
  sms_uri: string;
  description: string;
}

export interface HelplineDirectoryResponse {
  status: 'OK';
  has_journey_context: boolean;
  resolved_std_code?: string | null;
  recommended_channel_id: string;
  recommended_reason: string;
  channels: HelplineChannelItem[];
  sms_commands: OfflineSmsCommand[];
  railmadad_url: string;
  irctc_equery_url: string;
  irctc_tdr_email: string;
  refund_rules_url: string;
  mailto_tdr_uri?: string | null;
  prefilled_complaint_summary: string;
  spoken_script: string;
}

export type HelplineCategory =
  | 'MISSED_CONNECTION_TDR'
  | 'EMERGENCY_139_ESCALATION'
  | 'FOG_DELAY_ASSISTANCE'
  | 'GENERAL_SUPPORT';

export type HelplineTicketStatus = 'OPEN' | 'ACKNOWLEDGED' | 'RESOLVED';

export interface HelplineRequestCreate {
  category: Exclude<HelplineCategory, 'EMERGENCY_139_ESCALATION'>;
  train_id?: string | null;
  journey_id?: string | null;
  station_code?: string | null;
  notes?: string;
}

export interface HelplineTicketPublicResponse {
  ticket_id: string;
  status: HelplineTicketStatus;
  category: HelplineCategory;
  train_id?: string | null;
  journey_id?: string | null;
  station_code?: string | null;
  notes: string;
  recommended_action: string;
  operator_note?: string | null;
  created_at: string;
  updated_at: string;
}

export interface HelplineTicketCreateResponse extends HelplineTicketPublicResponse {
  access_token: string;
}

export interface HelplineTicketAdminResponse extends HelplineTicketPublicResponse {
  dispatch_mode: 'SNS_OPERATOR_ALERT' | 'OPERATOR_QUEUE';
}

export interface HelplineTicketListResponse {
  status: 'OK';
  tickets: HelplineTicketAdminResponse[];
  next_cursor?: string | null;
  total_matching: number;
}

export interface HelplineAdminUpdateRequest {
  status: HelplineTicketStatus;
  operator_note: string;
}
