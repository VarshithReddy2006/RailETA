import helplineFixture from '../data/railway_helplines.json';
import { buildStaticHelplineDirectory, redactPiiText } from './helplineShared';
import {
  haversineKm,
  loadIndiaRailData,
  resolveJourneyStations,
  type ResolvedStop,
} from '../data/indiaRailData';
import {
  compareMockCorridorTrains,
  getMockNationalFleet,
  getMockNationalTrainDetail,
  getMockWeatherGrid,
  loadMockCheckins,
  submitMockCheckin,
} from './nationalMock';
import type {
  AdminFleetResponse,
  AdminWeatherConfig,
  AdminWeatherUpdateRequest,
  AlertSubscriptionRequest,
  AlertSubscriptionResponse,
  AlternativeService,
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
  PaceStatus,
  RiskBand,
  ScenarioPresetId,
  SimulateRequest,
  VoiceQueryResponse,
  StationPropagation,
  TrainCheckinRequest,
  TrainCheckinResponse,
  WeatherGridResponse,
} from '../types/api';

const storedJourneys = new Map<string, JourneyPlanResponse>();
const storedRequests = new Map<string, JourneyPlanRequest>();

function persistMockEntry(id: string, req: JourneyPlanRequest, resp: JourneyPlanResponse) {
  storedRequests.set(id, req);
  storedJourneys.set(id, resp);
  try {
    sessionStorage.setItem(`raileta_mock_req_${id}`, JSON.stringify(req));
    sessionStorage.setItem(`raileta_mock_resp_${id}`, JSON.stringify(resp));
  } catch {
    // Ignore storage quota or SSR errors
  }
}

function loadMockEntry(id: string): {
  req?: JourneyPlanRequest;
  resp?: JourneyPlanResponse;
} {
  let req = storedRequests.get(id);
  let resp = storedJourneys.get(id);
  try {
    if (!req) {
      const rawReq = sessionStorage.getItem(`raileta_mock_req_${id}`);
      if (rawReq) {
        req = JSON.parse(rawReq) as JourneyPlanRequest;
        storedRequests.set(id, req);
      }
    }
    if (!resp) {
      const rawResp = sessionStorage.getItem(`raileta_mock_resp_${id}`);
      if (rawResp) {
        resp = JSON.parse(rawResp) as JourneyPlanResponse;
        storedJourneys.set(id, resp);
      }
    }
  } catch {
    // Ignore storage parse errors
  }
  return { req, resp };
}

function addMinutesIso(baseIso: string, minutes: number): string {
  const ms = new Date(baseIso).getTime() + Math.round(minutes) * 60_000;
  return new Date(ms).toISOString();
}

function stopToIso(journeyDate: string, day: number, hhmm: string, fallbackIso: string): string {
  if (!hhmm || !/^\d{2}:\d{2}$/.test(hhmm)) return fallbackIso;
  const baseMs = new Date(`${journeyDate}T${hhmm}:00+05:30`).getTime();
  if (Number.isNaN(baseMs)) return fallbackIso;
  const dayOffsetMs = Math.max(0, day - 1) * 86_400_000;
  return new Date(baseMs + dayOffsetMs).toISOString();
}

async function buildDynamicMockResponse(
  journeyId: string,
  req: JourneyPlanRequest,
  initialDelay: number,
  presetId: ScenarioPresetId = 'clear',
  simulateStale = false,
  scenarioSource: 'DEFAULT' | 'ADMIN_BROADCAST' | 'USER' = 'DEFAULT',
  shouldPersist = true
): Promise<JourneyPlanResponse> {
  const dataset = await loadIndiaRailData();
  const origin = req.origin_station.trim().toUpperCase();
  const destination = req.destination_station.trim().toUpperCase();
  const trainId = req.train_id.trim().toUpperCase();

  const resolved = resolveJourneyStations(dataset, trainId, origin, destination);
  const stops: ResolvedStop[] =
    resolved.stops.length >= 2
      ? resolved.stops
      : [
          {
            station: dataset.byCode.get(origin) ?? {
              c: origin,
              n: origin,
              la: 17.3924,
              ln: 78.4673,
              s: '',
            },
            arr: '',
            dep: '07:00',
            day: 1,
          },
          {
            station: dataset.byCode.get(destination) ?? {
              c: destination,
              n: destination,
              la: 17.7219,
              ln: 83.2896,
              s: '',
            },
            arr: '18:00',
            dep: '',
            day: 1,
          },
        ];

  const startDay = stops[0].day || 1;
  const startTime = stops[0].dep || stops[0].arr || '07:00';
  const baseStartIso = `${req.journey_date}T${startTime}:00+05:30`;

  const cumKm: number[] = [0];
  for (let i = 1; i < stops.length; i++) {
    const seg = haversineKm(
      stops[i - 1].station.la,
      stops[i - 1].station.ln,
      stops[i].station.la,
      stops[i].station.ln
    );
    cumKm.push(cumKm[i - 1] + Math.max(2, seg));
  }
  const totalKm = Math.max(10, cumKm[cumKm.length - 1]);

  const isFog = presetId === 'winter_fog' || presetId === 'severe_fog';
  const isLightDelay = presetId === 'moderate_delay';
  const extraCorridorDelay =
    presetId === 'severe_fog' ? 24 : presetId === 'winter_fog' ? 10 : isLightDelay ? 4 : 0;

  let cumulativeExtra = 0;
  let disruptedCount = 0;
  let prevStopMs = new Date(baseStartIso).getTime();

  const sections: StationPropagation[] = stops.map((stop, idx) => {
    const st = stop.station;
    const frac = cumKm[idx] / totalKm;
    const relDay = Math.max(1, (stop.day || 1) - startDay + 1);
    const estFallbackIso = addMinutesIso(baseStartIso, Math.round((cumKm[idx] / 55) * 60));

    const timeStr = stop.arr || stop.dep;
    let scheduledIso = timeStr ? stopToIso(req.journey_date, relDay, timeStr, estFallbackIso) : estFallbackIso;

    // Ensure strictly non-decreasing schedule timestamps across midnight transitions
    let schedMs = new Date(scheduledIso).getTime();
    if (idx > 0 && schedMs < prevStopMs) {
      while (schedMs < prevStopMs) {
        schedMs += 86_400_000;
      }
      scheduledIso = new Date(schedMs).toISOString();
    }
    prevStopMs = schedMs;

    let dwell = 0;
    if (idx > 0 && idx < stops.length - 1) {
      if (stop.arr && stop.dep) {
        const arrIso = stopToIso(req.journey_date, relDay, stop.arr, scheduledIso);
        const depIso = stopToIso(req.journey_date, relDay, stop.dep, scheduledIso);
        const diff = Math.round((new Date(depIso).getTime() - new Date(arrIso).getTime()) / 60_000);
        dwell = diff >= 0 && diff <= 120 ? diff : 2;
      } else {
        dwell = 2;
      }
    }

    const inFogZone =
      isFog &&
      (st.la >= 23.0 ? frac >= 0.1 && frac <= 0.75 : frac >= 0.2 && frac <= 0.55);
    if (inFogZone) disruptedCount++;

    const extraAtStop = inFogZone
      ? Math.max(1, Math.round(extraCorridorDelay / Math.max(1, stops.length * 0.35)))
      : 0;
    cumulativeExtra = Math.min(extraCorridorDelay, cumulativeExtra + extraAtStop);

    const p50Delay = Math.max(0, initialDelay + cumulativeExtra);
    const spread = Math.round((isFog ? 18 : 8) + frac * (isFog ? 20 : 10));
    const p10Delay = Math.max(0, p50Delay - Math.round(spread * 0.55));
    const p90Delay = p50Delay + spread;

    const istHour = Number(
      new Date(scheduledIso).toLocaleTimeString('en-GB', {
        timeZone: 'Asia/Kolkata',
        hour: '2-digit',
        hour12: false,
      })
    );
    const istTimeStr = new Date(scheduledIso).toLocaleTimeString('en-GB', {
      timeZone: 'Asia/Kolkata',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    });
    const earlyMorning = istHour >= 2 && istHour <= 7;
    const fogLevel: StationPropagation['fog_level'] =
      inFogZone && st.la >= 23.0
        ? 'DENSE_FOG'
        : inFogZone || (earlyMorning && st.la < 23.0)
          ? 'MIST_RISK'
          : 'CLEAR';
    const visKm = fogLevel === 'DENSE_FOG' ? 0.35 : fogLevel === 'MIST_RISK' ? 1.8 : 9.4;
    const tempC = st.la >= 23.0 ? (earlyMorning ? 11 : 17) : earlyMorning ? 17 : 25;
    const humidityPct = fogLevel === 'DENSE_FOG' ? 96 : fogLevel === 'MIST_RISK' ? 94 : 58;

    return {
      station_code: st.c,
      station_name: st.n,
      scheduled_arrival: scheduledIso,
      predicted_p10: addMinutesIso(scheduledIso, p10Delay),
      predicted_p50: addMinutesIso(scheduledIso, p50Delay),
      predicted_p90: addMinutesIso(scheduledIso, p90Delay),
      dwell_minutes: dwell,
      delay_minutes_p50: p50Delay,
      is_disrupted: inFogZone || fogLevel !== 'CLEAR',
      lat: st.la,
      lng: st.ln,
      is_major_stop: true,
      crossing_time_ist: istTimeStr,
      visibility_km: visKm,
      temperature_c: tempC,
      humidity_pct: humidityPct,
      fog_level: fogLevel,
      fog_label:
        fogLevel === 'DENSE_FOG'
          ? `Dense Fog · ${visKm.toFixed(1)} km`
          : fogLevel === 'MIST_RISK'
            ? `Morning/Night Mist · ${visKm.toFixed(1)} km`
            : `Clear · ${visKm.toFixed(1)} km`,
    };
  });

  const last = sections[sections.length - 1];
  const nowIso = new Date().toISOString();
  const observedIso = addMinutesIso(nowIso, simulateStale ? -22 : -4);

  let connection: JourneyPlanResponse['connection'] = null;
  const alternatives: AlternativeService[] = [];

  if (req.connection) {
    const connDepMs = new Date(req.connection.departure_at).getTime();
    const p50Ms = new Date(last.predicted_p50).getTime();
    const p90Ms = new Date(last.predicted_p90).getTime();
    const minM = req.connection.minimum_transfer_minutes;
    const bufferP50 = Math.round((connDepMs - p50Ms) / 60_000) - minM;
    const bufferP90 = Math.round((connDepMs - p90Ms) / 60_000) - minM;

    let riskBand: RiskBand = 'SAFE';
    let reason = `Even the conservative P90 arrival leaves a +${bufferP90} min buffer above your ${minM} min transfer time.`;
    if (connDepMs <= Date.now() - 86_400_000) {
      riskBand = 'DEPARTED';
      reason = 'The connecting train departure time has already passed.';
    } else if (bufferP50 < 0) {
      riskBand = 'HIGH_RISK';
      reason = `Median arrival leaves ${bufferP50} min margin below your ${minM} min transfer requirement.`;
    } else if (bufferP90 < 0) {
      riskBand = 'AT_RISK';
      reason = `Median arrival fits (+${bufferP50} min buffer), but later arrival misses the ${minM} min transfer by ${Math.abs(bufferP90)} min.`;
    }

    connection = {
      risk_band: riskBand,
      departure_at: new Date(connDepMs).toISOString(),
      minimum_transfer_minutes: minM,
      transfer_source: req.connection.transfer_source,
      buffer_p50_minutes: bufferP50,
      buffer_p90_minutes: bufferP90,
      reason,
    };

    if (riskBand === 'AT_RISK' || riskBand === 'HIGH_RISK') {
      const altMatch = resolved.corridorTrains.find(
        (m) => m.train.num !== resolved.matchedTrain?.num
      );
      const altDep = addMinutesIso(last.predicted_p90, minM + 23);
      alternatives.push({
        train_id: altMatch ? altMatch.train.num : 'ALT-204',
        train_name: altMatch
          ? `${altMatch.train.name} (Fixture)`
          : `${origin}–${destination} Later Express (Fixture)`,
        departure_at: altDep,
        buffer_after_p90_minutes: 23,
        source_name: 'DataMeet Timetable Fixture',
        retrieved_at: nowIso,
      });
    }
  }

  const warnings = ['SIMULATED_INPUT'];
  if (simulateStale) {
    warnings.push('STALE_OBSERVATION');
  }

  const actualOrigin = sections[0].station_code;
  const actualDest = sections[sections.length - 1].station_code;

  const response: JourneyPlanResponse = {
    journey_id: journeyId,
    train_id: resolved.routeLabel ?? trainId,
    origin_station: actualOrigin,
    destination_station: actualDest,
    journey_date: req.journey_date,
    status: 'PREDICTED',
    source: {
      type: 'SIMULATED',
      name: resolved.matchedTrain
        ? 'RailETA India Timetable (DataMeet)'
        : 'RailETA India Transfer Route',
      observed_at: observedIso,
      retrieved_at: nowIso,
      freshness: simulateStale ? 'STALE' : 'FRESH',
      age_minutes: simulateStale ? 22 : 4,
    },
    arrival: {
      scheduled_at: last.scheduled_arrival,
      p10: last.predicted_p10,
      p50: last.predicted_p50,
      p90: last.predicted_p90,
    },
    sections,
    connection,
    alternatives,
    drivers: [
      {
        factor: 'Observed / Initial Delay',
        impact_label: `+${initialDelay} min`,
        description: `Anchored to +${initialDelay} min delay across ${sections.length} scheduled halts (${Math.round(totalKm)} km).`,
      },
      {
        factor: isFog ? 'Weather / Fog Corridor Factor' : 'Normal Section Runtime',
        impact_label: isFog ? `+${extraCorridorDelay} min` : '0 min',
        description: isFog
          ? `Reduced visibility across ${disruptedCount} stations widens the arrival window.`
          : 'No active weather disruption applied along the route.',
      },
      {
        factor: 'Scheduled Station Halts',
        impact_label: `${sections.length} real stops`,
        description: 'Built from actual Indian Railways scheduled arrival/departure halts.',
      },
    ],
    method: 'BASELINE',
    model_version: 'baseline-india-v1.2',
    scenario_source: scenarioSource,
    warnings,
  };

  if (shouldPersist) {
    persistMockEntry(journeyId, req, response);
  }
  return response;
}

export const mockApi = {
  async voiceTextQuery(
    text: string,
    opts: { language?: string; journeyId?: string | null } = {}
  ): Promise<VoiceQueryResponse> {
    await new Promise((r) => setTimeout(r, 250));
    const isHindi = opts.language === 'hi-IN' || /[\u0900-\u097F]/.test(text);
    return {
      transcript: text,
      language_code: opts.language && opts.language !== 'unknown' ? opts.language : isHindi ? 'hi-IN' : 'en-IN',
      intent: 'train_status',
      answer_text: isHindi
        ? 'ट्रेन 12302 CNB पर थी और 35 मिनट देरी से चल रही है। (सिमुलेटेड डेटा)'
        : 'Train 12302 was last seen at CNB, running 35 minutes late. (simulated data)',
      audio_base64: null,
      audio_mime_type: null,
      journey_id: opts.journeyId ?? null,
      train_id: '12302',
      data_source: 'SIMULATED',
      warnings: ['MOCK_MODE'],
    };
  },
  async voiceQuery(
    opts: { language?: string; journeyId?: string | null } = {}
  ): Promise<VoiceQueryResponse> {
    await new Promise((r) => setTimeout(r, 900));
    const isHindi = opts.language === 'hi-IN';
    return {
      transcript: isHindi ? 'ट्रेन 12302 कहाँ है?' : 'Where is train 12302?',
      language_code: opts.language && opts.language !== 'unknown' ? opts.language : 'en-IN',
      intent: 'train_status',
      answer_text: isHindi
        ? 'ट्रेन 12302 CNB पर थी और 35 मिनट देरी से चल रही है। (सिमुलेटेड डेटा)'
        : 'Train 12302 was last seen at CNB, running 35 minutes late. (simulated data)',
      audio_base64: null,
      audio_mime_type: null,
      journey_id: opts.journeyId ?? null,
      train_id: '12302',
      data_source: 'SIMULATED',
      warnings: ['MOCK_MODE'],
    };
  },  async health(): Promise<HealthResponse> {
    return { status: 'ok', version: '0.3.0-india-schedules', environment: 'local-mock' };
  },

  async planJourney(req: JourneyPlanRequest): Promise<JourneyPlanResponse> {
    const id = `jr_${Math.random().toString(36).slice(2, 8)}`;
    const hasSaved = hasSavedMockWeather();
    const corridor = !req.scenario && req.apply_corridor_weather && hasSaved ? loadMockWeather() : null;
    const chk = !req.scenario && req.apply_corridor_weather && !hasSaved
      ? loadMockCheckins()[req.train_id.trim().toUpperCase()]
      : undefined;
    const delay = req.scenario?.initial_delay_minutes ?? corridor?.initial_delay_minutes ?? chk?.delay_minutes ?? 0;
    const preset: ScenarioPresetId =
      req.scenario?.preset_id ?? corridor?.preset_id ?? (chk && chk.delay_minutes >= 15 ? 'moderate_delay' : 'clear');
    const stale = req.scenario?.simulate_stale ?? corridor?.simulate_stale ?? false;
    const scenarioSource = req.scenario || chk
      ? 'USER'
      : corridor
        ? 'ADMIN_BROADCAST'
        : 'DEFAULT';
    const resp = await buildDynamicMockResponse(id, req, delay, preset, stale, scenarioSource);
    if (chk) {
      resp.source = {
        ...resp.source,
        type: 'CROWDSOURCED',
        name: 'RailETA Crowdsourced Passenger Check-in (Unverified)',
        observed_at: chk.observed_at,
        age_minutes: 0,
        freshness: 'FRESH',
      };
      if (!resp.warnings.includes('PASSENGER_REPORTED_ANCHOR')) {
        resp.warnings = ['PASSENGER_REPORTED_ANCHOR', ...resp.warnings];
      }
      persistMockEntry(id, req, resp);
    }
    return resp;
  },

  async getJourney(journeyId: string): Promise<JourneyPlanResponse> {
    const existing = loadMockEntry(journeyId).resp;
    if (existing) return existing;

    return buildDynamicMockResponse(
      journeyId,
      {
        train_id: '12728',
        origin_station: 'HYB',
        destination_station: 'VSKP',
        journey_date: '2026-12-18',
        connection: {
          departure_at: '2026-12-19T06:25:00+05:30',
          minimum_transfer_minutes: 25,
          transfer_source: 'USER_CONFIGURED',
        },
        scenario: {
          mode: 'SIMULATED',
          preset_id: 'winter_fog',
          initial_delay_minutes: 35,
        },
      },
      35,
      'winter_fog',
      false
    );
  },

  async simulateJourney(journeyId: string, req: SimulateRequest): Promise<JourneyPlanResponse> {
    const prevReq = loadMockEntry(journeyId).req;
    const prevResp = await this.getJourney(journeyId);
    const baseReq: JourneyPlanRequest = prevReq ?? {
      train_id: prevResp.train_id.split(' · ')[0],
      origin_station: prevResp.origin_station,
      destination_station: prevResp.destination_station,
      journey_date: prevResp.journey_date,
      connection: prevResp.connection
        ? {
            departure_at: prevResp.connection.departure_at,
            minimum_transfer_minutes: prevResp.connection.minimum_transfer_minutes,
            transfer_source: prevResp.connection.transfer_source,
          }
        : undefined,
    };

    return buildDynamicMockResponse(
      journeyId,
      baseReq,
      req.delay_minutes,
      req.preset_id ?? 'winter_fog',
      req.simulate_stale ?? false,
      'USER',
      req.persist !== false
    );
  },

  async subscribeAlert(
    journeyId: string,
    req: AlertSubscriptionRequest
  ): Promise<AlertSubscriptionResponse> {
    await new Promise((r) => setTimeout(r, 250));
    return {
      alert_id: `al_${Math.random().toString(36).slice(2, 8)}`,
      journey_id: journeyId,
      status: 'SUBSCRIBED',
      destination: req.destination,
      channel: req.channel,
      threshold: req.threshold,
      notice: 'Mock SNS subscription active. Alerts depend on update availability.',
    };
  },

  async getAdminWeather(): Promise<AdminWeatherConfig> {
    return loadMockWeather();
  },

  async getAdminFleet(): Promise<AdminFleetResponse> {
    return buildMockAdminFleet(loadMockWeather());
  },

  async updateAdminWeather(req: AdminWeatherUpdateRequest): Promise<AdminFleetResponse> {
    const meta = WEATHER_PRESET_META[req.preset_id];
    const next: AdminWeatherConfig = {
      preset_id: req.preset_id,
      initial_delay_minutes: req.initial_delay_minutes,
      disruption_factor: req.disruption_factor ?? meta.factor,
      simulate_stale: Boolean(req.simulate_stale),
      weather_summary: req.weather_summary?.trim() || meta.summary,
      visibility_km: req.visibility_km ?? meta.visibilityKm,
      temperature_c: req.temperature_c ?? meta.tempC,
      updated_at: new Date().toISOString(),
    };
    saveMockWeather(next);
    return buildMockAdminFleet(next);
  },

  async addCustomFleetTrain(req: FleetTrainCreateRequest): Promise<AdminFleetResponse> {
    const cleanId = req.train_id.trim().toUpperCase();
    const fixtureIds = new Set(['12728', '12302', '12734', '12759', '12627', '12841']);
    if (fixtureIds.has(cleanId)) {
      throw new Error(`Train ${cleanId} already exists in the canonical corridor fleet.`);
    }
    const existing = loadCustomTrains();
    if (!req.overwrite && existing.some((t) => t.train_id.toUpperCase() === cleanId)) {
      throw new Error(`Custom train ${cleanId} already exists. Enable overwrite to replace it.`);
    }
    const list = existing.filter((t) => t.train_id.toUpperCase() !== cleanId);
    list.push({ ...req, train_id: cleanId });
    saveCustomTrains(list);
    return buildMockAdminFleet(loadMockWeather());
  },

  async deleteCustomFleetTrain(trainId: string): Promise<AdminFleetResponse> {
    const upper = trainId.trim().toUpperCase();
    const list = loadCustomTrains().filter((t) => t.train_id.toUpperCase() !== upper);
    saveCustomTrains(list);
    return buildMockAdminFleet(loadMockWeather());
  },

  async getNationalFleet(params?: {
    simTimeIso?: string;
    weatherMode?: 'LIVE_GRID' | 'ADMIN_OVERRIDE';
    trainType?: string;
    search?: string;
    limit?: number;
  }): Promise<NationalFleetResponse> {
    return getMockNationalFleet({
      ...params,
      adminWeather: loadMockWeather(),
    });
  },

  async getNationalTrainDetail(
    trainId: string,
    params?: { simTimeIso?: string; weatherMode?: 'LIVE_GRID' | 'ADMIN_OVERRIDE' }
  ): Promise<FleetTrainStatus> {
    return getMockNationalTrainDetail(trainId, loadMockWeather(), params?.weatherMode);
  },

  async syncWeatherGrid(): Promise<WeatherGridResponse> {
    return getMockWeatherGrid();
  },

  async submitTrainCheckin(
    trainId: string,
    payload: TrainCheckinRequest
  ): Promise<TrainCheckinResponse> {
    return submitMockCheckin(trainId, payload);
  },

  async compareCorridorTrains(payload: JourneyCompareRequest): Promise<JourneyCompareResponse> {
    return compareMockCorridorTrains(
      payload.origin_station,
      payload.destination_station,
      payload.journey_date,
      payload.limit ?? 8
    );
  },

  async getHelplineDirectory(params?: {
    trainId?: string;
    stationCode?: string;
    riskBand?: RiskBand;
  }): Promise<HelplineDirectoryResponse> {
    return buildStaticHelplineDirectory(params);
  },

  async createHelplineRequest(
    payload: HelplineRequestCreate
  ): Promise<HelplineTicketCreateResponse> {
    if ((payload as { category: string }).category === 'EMERGENCY_139_ESCALATION') {
      throw new Error(
        'For urgent medical or security emergencies, dial 139 (Press 1) or 112 directly instead of submitting a web ticket.'
      );
    }
    const id = `hlp_${Math.random().toString(16).slice(2, 12)}`;
    const access_token = `tok_${Math.random().toString(36).slice(2)}${Math.random().toString(36).slice(2)}`;
    const now = new Date().toISOString();
    const safeNotes = redactPiiText((payload.notes ?? '').trim());
    const cleanTrain = payload.train_id?.trim().toUpperCase() || null;
    const cleanStation = payload.station_code?.trim().toUpperCase() || null;
    const refundUrl = helplineFixture.portals.refund_rules_url;
    const recommended_action =
      payload.category === 'MISSED_CONNECTION_TDR'
        ? `Dial 14646 or review official IRCTC refund/TDR deadlines (${refundUrl}). If using etickets@irctc.co.in, email from your IRCTC-registered address only.`
        : `Your anonymous ticket was logged for operator guidance. For direct rail updates dial 139 or SMS 'SPOT ${cleanTrain ?? '<TRAIN-NO>'}' to 139.`;

    const stored: MockStoredHelplineTicket = {
      ticket_id: id,
      status: 'OPEN',
      category: payload.category,
      train_id: cleanTrain,
      journey_id: payload.journey_id ?? null,
      station_code: cleanStation,
      notes: safeNotes,
      recommended_action,
      dispatch_mode: 'OPERATOR_QUEUE',
      operator_note: null,
      created_at: now,
      updated_at: now,
      access_token,
    };
    const existing = loadMockHelplineTickets();
    saveMockHelplineTickets([stored, ...existing]);
    const { access_token: _tok, dispatch_mode: _dm, ...pub } = stored;
    return { ...pub, access_token };
  },

  async getHelplineRequest(
    ticketId: string,
    accessToken: string
  ): Promise<HelplineTicketPublicResponse> {
    const found = loadMockHelplineTickets().find((t) => t.ticket_id === ticketId);
    if (!found || !accessToken || found.access_token !== accessToken.trim()) {
      throw new Error(`Helpline ticket '${ticketId}' not found.`);
    }
    const { access_token: _tok, dispatch_mode: _dm, ...pub } = found;
    return pub;
  },

  async listAdminHelplineRequests(params?: {
    status?: HelplineTicketStatus | '';
    category?: string;
    limit?: number;
    cursor?: string | null;
  }): Promise<HelplineTicketListResponse> {
    let items = loadMockHelplineTickets();
    if (params?.status) {
      items = items.filter((t) => t.status === params.status);
    }
    if (params?.category) {
      items = items.filter((t) => t.category === params.category);
    }
    const total_matching = items.length;
    const offset = params?.cursor ? Math.max(0, Number.parseInt(params.cursor, 10) || 0) : 0;
    const limit = Math.max(1, Math.min(params?.limit ?? 20, 100));
    const page = items.slice(offset, offset + limit);
    const next_cursor = offset + limit < total_matching ? String(offset + limit) : null;
    const tickets: HelplineTicketAdminResponse[] = page.map(({ access_token: _tok, ...rest }) => rest);
    return { status: 'OK', tickets, next_cursor, total_matching };
  },

  async updateAdminHelplineRequest(
    ticketId: string,
    payload: HelplineAdminUpdateRequest
  ): Promise<HelplineTicketAdminResponse> {
    const list = loadMockHelplineTickets();
    const idx = list.findIndex((t) => t.ticket_id === ticketId);
    if (idx === -1) throw new Error(`Ticket ${ticketId} not found.`);
    const updated: MockStoredHelplineTicket = {
      ...list[idx],
      status: payload.status,
      operator_note: payload.operator_note,
      updated_at: new Date().toISOString(),
    };
    list[idx] = updated;
    saveMockHelplineTickets(list);
    const { access_token: _tok, ...adminTicket } = updated;
    return adminTicket;
  },
};

type MockStoredHelplineTicket = HelplineTicketAdminResponse & { access_token: string };

function loadMockHelplineTickets(): MockStoredHelplineTicket[] {
  try {
    const raw = sessionStorage.getItem('raileta_mock_helpline_tickets');
    if (raw) return JSON.parse(raw);
  } catch {
    // ignore
  }
  return [];
}

function saveMockHelplineTickets(tickets: MockStoredHelplineTicket[]) {
  try {
    sessionStorage.setItem('raileta_mock_helpline_tickets', JSON.stringify(tickets));
  } catch {
    // ignore
  }
}

const WEATHER_PRESET_META: Record<
  ScenarioPresetId,
  { factor: number; summary: string; visibilityKm: number; tempC: number }
> = {
  clear: {
    factor: 1.0,
    summary: 'Clear Sky · 26°C · 10.0 km vis',
    visibilityKm: 10.0,
    tempC: 26,
  },
  moderate_delay: {
    factor: 1.1,
    summary: 'Light Rain · 21°C · 4.2 km vis',
    visibilityKm: 4.2,
    tempC: 21,
  },
  winter_fog: {
    factor: 1.25,
    summary: 'Winter Fog · 16°C · 1.4 km vis',
    visibilityKm: 1.4,
    tempC: 16,
  },
  severe_fog: {
    factor: 1.5,
    summary: 'Dense Fog · 14°C · 0.6 km vis',
    visibilityKm: 0.6,
    tempC: 14,
  },
};

const DEFAULT_MOCK_WEATHER: AdminWeatherConfig = {
  preset_id: 'clear',
  initial_delay_minutes: 0,
  disruption_factor: 1.0,
  simulate_stale: false,
  weather_summary: 'Clear Sky · 26°C · 10.0 km vis',
  visibility_km: 10.0,
  temperature_c: 26,
  updated_at: new Date().toISOString(),
};

function hasSavedMockWeather(): boolean {
  try {
    return Boolean(sessionStorage.getItem('raileta_admin_weather'));
  } catch {
    return false;
  }
}

function loadMockWeather(): AdminWeatherConfig {
  try {
    const raw = sessionStorage.getItem('raileta_admin_weather');
    if (raw) return JSON.parse(raw) as AdminWeatherConfig;
  } catch {
    // Ignore storage errors
  }
  return { ...DEFAULT_MOCK_WEATHER, updated_at: new Date().toISOString() };
}

function saveMockWeather(cfg: AdminWeatherConfig) {
  try {
    sessionStorage.setItem('raileta_admin_weather', JSON.stringify(cfg));
  } catch {
    // Ignore storage errors
  }
}

function loadCustomTrains(): FleetTrainCreateRequest[] {
  try {
    const raw = sessionStorage.getItem('raileta_custom_fleet_trains');
    if (raw) return JSON.parse(raw) as FleetTrainCreateRequest[];
  } catch {
    // Ignore storage errors
  }
  return [];
}

function saveCustomTrains(trains: FleetTrainCreateRequest[]) {
  try {
    sessionStorage.setItem('raileta_custom_fleet_trains', JSON.stringify(trains));
  } catch {
    // Ignore storage errors
  }
}

const DEFAULT_FLEET_SPECS: Array<{
  trainId: string;
  name: string;
  type: string;
  from: string;
  to: string;
  scheduledSpeed: number;
  progressPct: number;
  delayBias: number;
  cutoffBufferMin: number;
}> = [
  {
    trainId: '12728',
    name: 'Godavari SF Express',
    type: 'Superfast',
    from: 'HYB',
    to: 'VSKP',
    scheduledSpeed: 76,
    progressPct: 64,
    delayBias: -33,
    cutoffBufferMin: 55,
  },
  {
    trainId: '12302',
    name: 'New Delhi-Howrah Rajdhani Express',
    type: 'Superfast Rajdhani',
    from: 'NDLS',
    to: 'HWH',
    scheduledSpeed: 82,
    progressPct: 34,
    delayBias: 0,
    cutoffBufferMin: 18,
  },
  {
    trainId: '12734',
    name: 'Narayanadri Express',
    type: 'Express',
    from: 'SC',
    to: 'TPTY',
    scheduledSpeed: 64,
    progressPct: 52,
    delayBias: -21,
    cutoffBufferMin: 28,
  },
  {
    trainId: '12759',
    name: 'Charminar Express',
    type: 'Superfast',
    from: 'MAS',
    to: 'HYB',
    scheduledSpeed: 74,
    progressPct: 71,
    delayBias: -31,
    cutoffBufferMin: 60,
  },
  {
    trainId: '12740',
    name: 'Secunderabad-Vizag Garib Rath',
    type: 'Garib Rath',
    from: 'SC',
    to: 'VSKP',
    scheduledSpeed: 78,
    progressPct: 45,
    delayBias: -15,
    cutoffBufferMin: 35,
  },
  {
    trainId: '12304',
    name: 'Poorva Express',
    type: 'Superfast',
    from: 'NDLS',
    to: 'HWH',
    scheduledSpeed: 75,
    progressPct: 56,
    delayBias: -4,
    cutoffBufferMin: 22,
  },
];

async function buildMockAdminFleet(weather: AdminWeatherConfig): Promise<AdminFleetResponse> {
  const dataset = await loadIndiaRailData();
  const todayStr = new Date().toISOString().slice(0, 10);
  const customList = loadCustomTrains();

  const specs = [
    ...DEFAULT_FLEET_SPECS.map((s) => ({ ...s, isCustom: false, customStops: undefined as FleetTrainCreateRequest['stops'] | undefined })),
    ...customList.map((c) => ({
      trainId: c.train_id,
      name: c.train_name,
      type: 'Custom Corridor',
      from: c.origin_station,
      to: c.destination_station,
      scheduledSpeed: c.scheduled_speed_kmh,
      progressPct: c.starting_progress_pct,
      delayBias: c.initial_delay_minutes - weather.initial_delay_minutes,
      cutoffBufferMin: 32,
      isCustom: true,
      customStops: c.stops,
    })),
  ];

  const trains: FleetTrainStatus[] = [];

  for (const spec of specs) {
    let stops: ResolvedStop[] = [];
    if (spec.customStops && spec.customStops.length >= 2) {
      stops = spec.customStops.map((st) => ({
        station: {
          c: st.station_code,
          n: st.station_name,
          la: st.lat,
          ln: st.lng,
          s: '',
        },
        arr: st.scheduled_arrival_hhmm ?? '',
        dep: st.scheduled_departure_hhmm ?? '',
        day: st.day_offset + 1,
      }));
    } else {
      const resolved = resolveJourneyStations(dataset, spec.trainId, spec.from, spec.to);
      stops = resolved.stops;
    }

    if (stops.length < 2) continue;

    const effectiveDelay = Math.max(0, weather.initial_delay_minutes + spec.delayBias);
    const weatherIsFoggy =
      weather.preset_id === 'winter_fog' || weather.preset_id === 'severe_fog';
    const isNorthCorridor = stops.some((s) => s.station.la >= 22.0);
    const isFoggedTrain = weatherIsFoggy && (isNorthCorridor || spec.trainId === '12734');

    const baseStartIso = `${todayStr}T${stops[0].dep || '08:00'}:00+05:30`;
    let prevMs = new Date(baseStartIso).getTime();

    const sections: StationPropagation[] = stops.map((st, idx) => {
      const frac = idx / Math.max(1, stops.length - 1);
      const fallbackIso = addMinutesIso(baseStartIso, idx * 42);
      let schedIso = st.arr || st.dep ? stopToIso(todayStr, st.day, st.arr || st.dep, fallbackIso) : fallbackIso;
      let schedMs = new Date(schedIso).getTime();
      if (idx > 0 && schedMs < prevMs) {
        while (schedMs < prevMs) schedMs += 86_400_000;
        schedIso = new Date(schedMs).toISOString();
      }
      prevMs = schedMs;

      const inFog =
        weatherIsFoggy &&
        (st.station.la >= 22.0 ? frac >= 0.14 && frac <= 0.68 : spec.trainId === '12734' && frac >= 0.3 && frac <= 0.55);

      const p50Delay = effectiveDelay + (inFog ? Math.round(weather.disruption_factor * 8) : 0);
      const spread = inFog ? 22 : 8;
      return {
        station_code: st.station.c,
        station_name: st.station.n,
        scheduled_arrival: schedIso,
        predicted_p10: addMinutesIso(schedIso, Math.max(0, p50Delay - Math.round(spread * 0.5))),
        predicted_p50: addMinutesIso(schedIso, p50Delay),
        predicted_p90: addMinutesIso(schedIso, p50Delay + spread),
        dwell_minutes: idx === 0 || idx === stops.length - 1 ? 0 : 2,
        delay_minutes_p50: p50Delay,
        is_disrupted: inFog,
        lat: st.station.la,
        lng: st.station.ln,
        is_major_stop: true,
      };
    });

    const scaled = (spec.progressPct / 100) * Math.max(1, sections.length - 1);
    const idx = Math.min(Math.floor(scaled), Math.max(0, sections.length - 2));
    const localT = Math.max(0, Math.min(1, scaled - idx));
    const curSec = sections[idx];
    const nxtSec = sections[Math.min(idx + 1, sections.length - 1)];

    const curLat = Number(
      ((curSec.lat ?? 17.39) + ((nxtSec.lat ?? 17.72) - (curSec.lat ?? 17.39)) * localT).toFixed(4)
    );
    const curLng = Number(
      ((curSec.lng ?? 78.47) + ((nxtSec.lng ?? 83.29) - (curSec.lng ?? 78.47)) * localT).toFixed(4)
    );

    const activeFogHere = Boolean(curSec.is_disrupted || nxtSec.is_disrupted || (isNorthCorridor && weatherIsFoggy));

    let speedKmh = spec.scheduledSpeed;
    let paceStatus: PaceStatus = 'NORMAL';
    if (activeFogHere && weather.preset_id === 'severe_fog') {
      speedKmh = Math.max(24, Math.round(spec.scheduledSpeed * 0.39));
      paceStatus = 'FOG_CRAWL';
    } else if (activeFogHere || effectiveDelay >= 14) {
      speedKmh = Math.max(36, Math.round(spec.scheduledSpeed * 0.72));
      paceStatus = 'SLOW';
    } else if (effectiveDelay <= 3) {
      speedKmh = Math.min(125, spec.scheduledSpeed + 2);
      paceStatus = 'FAST';
    }

    const last = sections[sections.length - 1];
    const p50Delay = last.delay_minutes_p50;
    const riskBand: RiskBand =
      p50Delay >= 32
        ? 'HIGH_RISK'
        : p50Delay >= 12 || activeFogHere
          ? 'AT_RISK'
          : 'SAFE';

    trains.push({
      train_id: spec.trainId,
      train_name: spec.name,
      train_type: spec.type,
      origin_station: sections[0].station_code,
      destination_station: last.station_code,
      route_label: `${sections[0].station_code} → ${last.station_code}`,
      current_lat: curLat,
      current_lng: curLng,
      current_station_code: curSec.station_code,
      current_station_name: curSec.station_name,
      next_station_code: nxtSec.station_code,
      next_station_name: nxtSec.station_name,
      current_segment: `${curSec.station_code} - ${nxtSec.station_code}`,
      progress_pct: spec.progressPct,
      speed_kmh: speedKmh,
      scheduled_speed_kmh: spec.scheduledSpeed,
      speed_delta_pct: Math.round(((speedKmh - spec.scheduledSpeed) / spec.scheduledSpeed) * 100),
      pace_status: paceStatus,
      delay_minutes_p50: p50Delay,
      scheduled_arrival: last.scheduled_arrival,
      eta_p10: last.predicted_p10,
      eta_p50: last.predicted_p50,
      eta_p90: last.predicted_p90,
      risk_band: riskBand,
      connection_is_demo: Boolean(spec.isCustom),
      is_in_fog_zone: isFoggedTrain,
      is_custom: spec.isCustom,
      drivers: [
        {
          factor: `Weather Impact (${weather.preset_id.replace('_', ' ')})`,
          impact_label: `${weather.disruption_factor.toFixed(1)}x`,
          description: activeFogHere
            ? `Low visibility (${weather.visibility_km.toFixed(1)} km) restricts speed to ${speedKmh} km/h.`
            : 'Clear downstream visibility allows normal/fast corridor running.',
        },
        {
          factor: 'Origin / Observed Delay',
          impact_label: `+${effectiveDelay}m`,
          description: `Anchored at ${sections[0].station_code} with +${effectiveDelay} min delay.`,
        },
        {
          factor: 'Dwell Accumulation',
          impact_label: `${Math.max(4, (sections.length - 2) * 2)}m total`,
          description: `Across ${sections.length} scheduled stops to ${last.station_code}.`,
        },
      ],
      sections,
    });
  }

  return {
    status: 'OK',
    source_type: 'SIMULATED',
    generated_at: new Date().toISOString(),
    weather,
    summary: {
      total_trains: trains.length,
      moving_slow_count: trains.filter(
        (t) => t.pace_status === 'SLOW' || t.pace_status === 'FOG_CRAWL'
      ).length,
      threatened_connections_count: trains.filter(
        (t) => t.risk_band === 'AT_RISK' || t.risk_band === 'HIGH_RISK'
      ).length,
    },
    trains,
  };
}
