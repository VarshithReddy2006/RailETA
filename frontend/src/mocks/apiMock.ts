import {
  haversineKm,
  loadIndiaRailData,
  resolveJourneyStations,
  type ResolvedStop,
} from '../data/indiaRailData';
import type {
  AlertSubscriptionRequest,
  AlertSubscriptionResponse,
  AlternativeService,
  HealthResponse,
  JourneyPlanRequest,
  JourneyPlanResponse,
  RiskBand,
  ScenarioPresetId,
  SimulateRequest,
  StationPropagation,
} from '../types/api';

const storedJourneys = new Map<string, JourneyPlanResponse>();
const storedRequests = new Map<string, JourneyPlanRequest>();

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
  presetId: ScenarioPresetId = 'winter_fog',
  simulateStale = false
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

    return {
      station_code: st.c,
      station_name: st.n,
      scheduled_arrival: scheduledIso,
      predicted_p10: addMinutesIso(scheduledIso, p10Delay),
      predicted_p50: addMinutesIso(scheduledIso, p50Delay),
      predicted_p90: addMinutesIso(scheduledIso, p90Delay),
      dwell_minutes: dwell,
      delay_minutes_p50: p50Delay,
      is_disrupted: inFogZone,
      lat: st.la,
      lng: st.ln,
      is_major_stop: true,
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
    warnings,
  };

  storedRequests.set(journeyId, req);
  storedJourneys.set(journeyId, response);
  return response;
}

export const mockApi = {
  async health(): Promise<HealthResponse> {
    return { status: 'ok', version: '0.3.0-india-schedules', environment: 'local-mock' };
  },

  async planJourney(req: JourneyPlanRequest): Promise<JourneyPlanResponse> {
    const id = `jr_${Math.random().toString(36).slice(2, 8)}`;
    const delay = req.scenario?.initial_delay_minutes ?? 35;
    const preset = req.scenario?.preset_id ?? 'winter_fog';
    const stale = req.scenario?.simulate_stale ?? false;
    return buildDynamicMockResponse(id, req, delay, preset, stale);
  },

  async getJourney(journeyId: string): Promise<JourneyPlanResponse> {
    const existing = storedJourneys.get(journeyId);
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
    const prevReq = storedRequests.get(journeyId);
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
      req.simulate_stale ?? false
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
};
