import { mockApi } from '../mocks/apiMock';
import type {
  AdminFleetResponse,
  AdminWeatherConfig,
  AdminWeatherUpdateRequest,
  AlertSubscriptionRequest,
  AlertSubscriptionResponse,
  ErrorEnvelope,
  FleetTrainCreateRequest,
  FleetTrainStatus,
  HealthResponse,
  HelplineAdminUpdateRequest,
  HelplineDirectoryResponse,
  HelplineRequestCreate,
  HelplineTicketAdminResponse,
  HelplineTicketCreateResponse,
  HelplineTicketListResponse,
  HelplineTicketPublicResponse,
  HelplineTicketStatus,
  JourneyCompareRequest,
  JourneyCompareResponse,
  JourneyPlanRequest,
  JourneyPlanResponse,
  NationalFleetResponse,
  RiskBand,
  SimulateRequest,
  TrainCheckinRequest,
  TrainCheckinResponse,
  VoiceQueryResponse,
  WeatherGridResponse,
} from '../types/api';

const USE_MOCK = import.meta.env.VITE_USE_MOCK !== 'false';
const ENABLE_ADMIN_FLAG = import.meta.env.VITE_ENABLE_ADMIN === 'true';
const ADMIN_KEY_STORAGE = 'raileta_admin_key';
const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/+$/, '') ?? '';

export function getStoredAdminKey(): string {
  try {
    return window.sessionStorage.getItem(ADMIN_KEY_STORAGE)?.trim() ?? '';
  } catch {
    return '';
  }
}

export function setStoredAdminKey(key: string): void {
  try {
    const clean = key.trim();
    if (clean) {
      window.sessionStorage.setItem(ADMIN_KEY_STORAGE, clean);
    } else {
      window.sessionStorage.removeItem(ADMIN_KEY_STORAGE);
    }
  } catch {
    // Ignore storage restrictions
  }
}

export function clearStoredAdminKey(): void {
  try {
    window.sessionStorage.removeItem(ADMIN_KEY_STORAGE);
  } catch {
    // Ignore storage restrictions
  }
}

export function isAdminSwitcherVisible(): boolean {
  return ENABLE_ADMIN_FLAG || getStoredAdminKey().length > 0;
}

export function hasAdminAccessConfigured(): boolean {
  return ENABLE_ADMIN_FLAG || getStoredAdminKey().length > 0;
}

export class ApiClientError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(message: string, code = 'API_ERROR', status = 500) {
    super(message);
    this.name = 'ApiClientError';
    this.code = code;
    this.status = status;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  if (!API_BASE_URL) {
    throw new ApiClientError('VITE_API_BASE_URL is not configured.', 'MISSING_CONFIG', 500);
  }

  const adminKey = path.startsWith('/v1/admin') ? getStoredAdminKey() : '';
  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(adminKey ? { 'X-Admin-Key': adminKey } : {}),
      ...(init?.headers ?? {}),
    },
  });

  if (!res.ok) {
    let message = `Request failed with status ${res.status}`;
    let code = 'HTTP_ERROR';
    try {
      const errBody = (await res.json()) as Partial<ErrorEnvelope>;
      if (errBody.error?.message) message = errBody.error.message;
      if (errBody.error?.code) code = errBody.error.code;
    } catch {
      // Ignore JSON parse failure on non-JSON error responses
    }
    throw new ApiClientError(message, code, res.status);
  }

  return (await res.json()) as T;
}

export const apiClient = {
  isMockMode: USE_MOCK,
  isLocalBackend:
    !USE_MOCK &&
    (API_BASE_URL.includes('localhost') || API_BASE_URL.includes('127.0.0.1')),
  isAdminFlagEnabled: ENABLE_ADMIN_FLAG,

  async health(): Promise<HealthResponse> {
    if (USE_MOCK) return mockApi.health();
    return requestJson<HealthResponse>('/health');
  },

  async planJourney(payload: JourneyPlanRequest): Promise<JourneyPlanResponse> {
    const requestPayload: JourneyPlanRequest =
      payload.scenario !== undefined
        ? payload
        : {
            ...payload,
            apply_corridor_weather: payload.apply_corridor_weather ?? true,
          };
    if (USE_MOCK) return mockApi.planJourney(requestPayload);
    return requestJson<JourneyPlanResponse>('/v1/journeys/plan', {
      method: 'POST',
      body: JSON.stringify(requestPayload),
    });
  },

  async getJourney(journeyId: string): Promise<JourneyPlanResponse> {
    if (USE_MOCK) return mockApi.getJourney(journeyId);
    return requestJson<JourneyPlanResponse>(`/v1/journeys/${encodeURIComponent(journeyId)}`);
  },

  async simulateJourney(journeyId: string, payload: SimulateRequest): Promise<JourneyPlanResponse> {
    if (USE_MOCK) return mockApi.simulateJourney(journeyId, payload);
    return requestJson<JourneyPlanResponse>(
      `/v1/journeys/${encodeURIComponent(journeyId)}/simulate`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    );
  },

  async subscribeAlert(
    journeyId: string,
    payload: AlertSubscriptionRequest
  ): Promise<AlertSubscriptionResponse> {
    if (USE_MOCK) return mockApi.subscribeAlert(journeyId, payload);
    return requestJson<AlertSubscriptionResponse>(
      `/v1/journeys/${encodeURIComponent(journeyId)}/alerts`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    );
  },

  async voiceQuery(
    audio: Blob,
    opts: { language?: string; journeyId?: string | null; pendingIntent?: 'catch_up' | null } = {}
  ): Promise<VoiceQueryResponse> {
    if (USE_MOCK) return mockApi.voiceQuery(opts);
    const params = new URLSearchParams();
    if (opts.language && opts.language !== 'unknown') params.set('language', opts.language);
    if (opts.journeyId) params.set('journey_id', opts.journeyId);
    if (opts.pendingIntent) params.set('pending_intent', opts.pendingIntent);
    const qs = params.toString();
    const rawType = audio.type || 'audio/webm';
    const contentType = rawType.startsWith('video/webm') ? rawType.replace('video/webm', 'audio/webm') : rawType;
    return requestJson<VoiceQueryResponse>(`/v1/voice/query${qs ? `?${qs}` : ''}`, {
      method: 'POST',
      body: audio,
      headers: { 'Content-Type': contentType },
    });
  },
  async voiceTextQuery(
    text: string,
    opts: { language?: string; journeyId?: string | null; pendingIntent?: 'catch_up' | null } = {}
  ): Promise<VoiceQueryResponse> {
    if (USE_MOCK) return mockApi.voiceTextQuery(text, opts);
    return requestJson<VoiceQueryResponse>('/v1/voice/ask-text', {
      method: 'POST',
      body: JSON.stringify({
        text,
        language: opts.language && opts.language !== 'unknown' ? opts.language : 'unknown',
        journey_id: opts.journeyId ?? null,
        pending_intent: opts.pendingIntent ?? null,
      }),
    });
  },
  async getAdminFleet(): Promise<AdminFleetResponse> {
    if (USE_MOCK) return mockApi.getAdminFleet();
    return requestJson<AdminFleetResponse>('/v1/admin/fleet');
  },

  async getAdminWeather(): Promise<AdminWeatherConfig> {
    if (USE_MOCK) return mockApi.getAdminWeather();
    return requestJson<AdminWeatherConfig>('/v1/admin/weather');
  },

  async updateAdminWeather(payload: AdminWeatherUpdateRequest): Promise<AdminFleetResponse> {
    if (USE_MOCK) return mockApi.updateAdminWeather(payload);
    return requestJson<AdminFleetResponse>('/v1/admin/weather', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async addCustomFleetTrain(payload: FleetTrainCreateRequest): Promise<AdminFleetResponse> {
    if (USE_MOCK) return mockApi.addCustomFleetTrain(payload);
    return requestJson<AdminFleetResponse>('/v1/admin/fleet/trains', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async deleteCustomFleetTrain(trainId: string): Promise<AdminFleetResponse> {
    if (USE_MOCK) return mockApi.deleteCustomFleetTrain(trainId);
    return requestJson<AdminFleetResponse>(
      `/v1/admin/fleet/trains/${encodeURIComponent(trainId)}`,
      { method: 'DELETE' }
    );
  },

  async getNationalFleet(params?: {
    simTimeIso?: string;
    weatherMode?: 'LIVE_GRID' | 'ADMIN_OVERRIDE';
    trainType?: string;
    search?: string;
    limit?: number;
  }): Promise<NationalFleetResponse> {
    if (USE_MOCK) return mockApi.getNationalFleet(params);
    const qs = new URLSearchParams();
    if (params?.simTimeIso) qs.set('sim_time_iso', params.simTimeIso);
    if (params?.weatherMode) qs.set('weather_mode', params.weatherMode);
    if (params?.trainType) qs.set('train_type', params.trainType);
    if (params?.search) qs.set('search', params.search);
    if (params?.limit) qs.set('limit', String(params.limit));
    const q = qs.toString();
    return requestJson<NationalFleetResponse>(`/v1/admin/fleet/national${q ? `?${q}` : ''}`);
  },

  async getNationalTrainDetail(
    trainId: string,
    params?: { simTimeIso?: string; weatherMode?: 'LIVE_GRID' | 'ADMIN_OVERRIDE' }
  ): Promise<FleetTrainStatus> {
    if (USE_MOCK) return mockApi.getNationalTrainDetail(trainId, params);
    const qs = new URLSearchParams();
    if (params?.simTimeIso) qs.set('sim_time_iso', params.simTimeIso);
    if (params?.weatherMode) qs.set('weather_mode', params.weatherMode);
    const q = qs.toString();
    return requestJson<FleetTrainStatus>(
      `/v1/admin/fleet/national/${encodeURIComponent(trainId)}${q ? `?${q}` : ''}`
    );
  },

  async syncWeatherGrid(): Promise<WeatherGridResponse> {
    if (USE_MOCK) return mockApi.syncWeatherGrid();
    return requestJson<WeatherGridResponse>('/v1/admin/weather/sync-grid', { method: 'POST' });
  },

  async submitTrainCheckin(
    trainId: string,
    payload: TrainCheckinRequest
  ): Promise<TrainCheckinResponse> {
    if (USE_MOCK) return mockApi.submitTrainCheckin(trainId, payload);
    return requestJson<TrainCheckinResponse>(
      `/v1/trains/${encodeURIComponent(trainId)}/checkins`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    );
  },

  async compareCorridorTrains(payload: JourneyCompareRequest): Promise<JourneyCompareResponse> {
    if (USE_MOCK) return mockApi.compareCorridorTrains(payload);
    return requestJson<JourneyCompareResponse>('/v1/journeys/compare', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async getHelplineDirectory(params?: {
    trainId?: string;
    stationCode?: string;
    riskBand?: RiskBand;
  }): Promise<HelplineDirectoryResponse> {
    if (USE_MOCK) return mockApi.getHelplineDirectory(params);
    const qs = new URLSearchParams();
    if (params?.trainId) qs.set('train_id', params.trainId);
    if (params?.stationCode) qs.set('station_code', params.stationCode);
    if (params?.riskBand) qs.set('risk_band', params.riskBand);
    const q = qs.toString();
    return requestJson<HelplineDirectoryResponse>(`/v1/helpline/directory${q ? `?${q}` : ''}`);
  },

  async createHelplineRequest(
    payload: HelplineRequestCreate
  ): Promise<HelplineTicketCreateResponse> {
    if (USE_MOCK) return mockApi.createHelplineRequest(payload);
    return requestJson<HelplineTicketCreateResponse>('/v1/helpline/requests', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async getHelplineRequest(
    ticketId: string,
    accessToken: string
  ): Promise<HelplineTicketPublicResponse> {
    if (USE_MOCK) return mockApi.getHelplineRequest(ticketId, accessToken);
    return requestJson<HelplineTicketPublicResponse>(
      `/v1/helpline/requests/${encodeURIComponent(ticketId)}`,
      {
        headers: { 'X-Ticket-Token': accessToken },
      }
    );
  },

  async listAdminHelplineRequests(params?: {
    status?: HelplineTicketStatus | '';
    category?: string;
    limit?: number;
    cursor?: string | null;
  }): Promise<HelplineTicketListResponse> {
    if (USE_MOCK) return mockApi.listAdminHelplineRequests(params);
    const qs = new URLSearchParams();
    if (params?.status) qs.set('status', params.status);
    if (params?.category) qs.set('category', params.category);
    if (params?.limit) qs.set('limit', String(params.limit));
    if (params?.cursor) qs.set('cursor', params.cursor);
    const q = qs.toString();
    return requestJson<HelplineTicketListResponse>(
      `/v1/admin/helpline/requests${q ? `?${q}` : ''}`
    );
  },

  async updateAdminHelplineRequest(
    ticketId: string,
    payload: HelplineAdminUpdateRequest
  ): Promise<HelplineTicketAdminResponse> {
    if (USE_MOCK) return mockApi.updateAdminHelplineRequest(ticketId, payload);
    return requestJson<HelplineTicketAdminResponse>(
      `/v1/admin/helpline/requests/${encodeURIComponent(ticketId)}`,
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    );
  },
};
