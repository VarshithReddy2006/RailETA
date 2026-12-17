import { mockApi } from '../mocks/apiMock';
import type {
  AlertSubscriptionRequest,
  AlertSubscriptionResponse,
  ErrorEnvelope,
  HealthResponse,
  JourneyPlanRequest,
  JourneyPlanResponse,
  SimulateRequest,
} from '../types/api';

const USE_MOCK = import.meta.env.VITE_USE_MOCK !== 'false';
const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/+$/, '') ?? '';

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

  const res = await fetch(`${API_BASE_URL}${path}`, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
    ...init,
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

  async health(): Promise<HealthResponse> {
    if (USE_MOCK) return mockApi.health();
    return requestJson<HealthResponse>('/health');
  },

  async planJourney(payload: JourneyPlanRequest): Promise<JourneyPlanResponse> {
    if (USE_MOCK) return mockApi.planJourney(payload);
    return requestJson<JourneyPlanResponse>('/v1/journeys/plan', {
      method: 'POST',
      body: JSON.stringify(payload),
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
};
