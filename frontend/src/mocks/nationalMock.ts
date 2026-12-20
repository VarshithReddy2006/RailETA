import { haversineKm, loadIndiaRailData } from '../data/indiaRailData';
import type {
  AdminWeatherConfig,
  CongestionHotspotItem,
  FleetTrainStatus,
  HourlyScheduleBucket,
  JourneyCompareResponse,
  LifecycleEventItem,
  NationalFleetResponse,
  NationalFleetTrainItem,
  PaceStatus,
  RiskBand,
  ScenarioPresetId,
  StationPropagation,
  TrainCheckinRequest,
  TrainCheckinResponse,
  TrainFogOption,
  WeatherGridResponse,
  WeatherZoneItem,
} from '../types/api';

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const MOCK_CHECKINS_KEY = 'raileta_mock_train_checkins';

const DEFAULT_ZONES: WeatherZoneItem[] = [
  { zone_id: 'NDLS', zone_name: 'New Delhi', region: 'North', lat: 28.6419, lng: 77.2194, preset_id: 'winter_fog', visibility_km: 1.2, temperature_c: 13, weather_code: 45, precipitation_mm: 0, disruption_factor: 1.25, delay_bias_minutes: 18, summary: 'North Winter Fog · 1.2 km' },
  { zone_id: 'CNB', zone_name: 'Kanpur Central', region: 'North', lat: 26.4539, lng: 80.3512, preset_id: 'severe_fog', visibility_km: 0.6, temperature_c: 12, weather_code: 45, precipitation_mm: 0, disruption_factor: 1.5, delay_bias_minutes: 32, summary: 'North Fog · 0.6 km' },
  { zone_id: 'PRYJ', zone_name: 'Prayagraj Jn', region: 'North', lat: 25.4461, lng: 81.8256, preset_id: 'severe_fog', visibility_km: 0.7, temperature_c: 13, weather_code: 45, precipitation_mm: 0, disruption_factor: 1.5, delay_bias_minutes: 32, summary: 'North Fog · 0.7 km' },
  { zone_id: 'DDU', zone_name: 'Pt. DD Upadhyaya', region: 'North-East', lat: 25.2797, lng: 83.1202, preset_id: 'winter_fog', visibility_km: 1.3, temperature_c: 14, weather_code: 45, precipitation_mm: 0, disruption_factor: 1.25, delay_bias_minutes: 18, summary: 'North-East Fog · 1.3 km' },
  { zone_id: 'LKO', zone_name: 'Lucknow NR', region: 'North', lat: 26.8318, lng: 80.9209, preset_id: 'severe_fog', visibility_km: 0.8, temperature_c: 12.5, weather_code: 45, precipitation_mm: 0, disruption_factor: 1.5, delay_bias_minutes: 30, summary: 'North Fog · 0.8 km' },
  { zone_id: 'PNBE', zone_name: 'Patna Jn', region: 'East', lat: 25.6029, lng: 85.1376, preset_id: 'winter_fog', visibility_km: 1.5, temperature_c: 14.5, weather_code: 45, precipitation_mm: 0, disruption_factor: 1.25, delay_bias_minutes: 18, summary: 'East Winter Fog · 1.5 km' },
  { zone_id: 'HWH', zone_name: 'Howrah Jn', region: 'East', lat: 22.5839, lng: 88.3426, preset_id: 'moderate_delay', visibility_km: 4.5, temperature_c: 20, weather_code: 51, precipitation_mm: 0.2, disruption_factor: 1.1, delay_bias_minutes: 10, summary: 'East Haze · 4.5 km' },
  { zone_id: 'GHY', zone_name: 'Guwahati', region: 'North-East', lat: 26.1825, lng: 91.7495, preset_id: 'winter_fog', visibility_km: 1.6, temperature_c: 16, weather_code: 45, precipitation_mm: 0, disruption_factor: 1.25, delay_bias_minutes: 18, summary: 'NE Fog · 1.6 km' },
  { zone_id: 'HYB', zone_name: 'Hyderabad', region: 'South-Central', lat: 17.3924, lng: 78.4673, preset_id: 'clear', visibility_km: 10.0, temperature_c: 25, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear · 10.0 km' },
  { zone_id: 'BZA', zone_name: 'Vijayawada', region: 'South-Central', lat: 16.5186, lng: 80.6199, preset_id: 'clear', visibility_km: 9.6, temperature_c: 26.5, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear · 9.6 km' },
  { zone_id: 'VSKP', zone_name: 'Visakhapatnam', region: 'East Coast', lat: 17.7219, lng: 83.2896, preset_id: 'clear', visibility_km: 9.8, temperature_c: 27, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear Coastal · 9.8 km' },
  { zone_id: 'TPTY', zone_name: 'Tirupati', region: 'South-Central', lat: 13.6288, lng: 79.4192, preset_id: 'clear', visibility_km: 10.0, temperature_c: 27.5, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear · 10.0 km' },
  { zone_id: 'MAS', zone_name: 'Chennai Central', region: 'South', lat: 13.0827, lng: 80.275, preset_id: 'moderate_delay', visibility_km: 4.2, temperature_c: 28, weather_code: 51, precipitation_mm: 0.4, disruption_factor: 1.1, delay_bias_minutes: 10, summary: 'Light Haze · 4.2 km' },
  { zone_id: 'SBC', zone_name: 'KSR Bengaluru', region: 'South', lat: 12.9781, lng: 77.5697, preset_id: 'winter_fog', visibility_km: 1.8, temperature_c: 15, weather_code: 45, precipitation_mm: 0, disruption_factor: 1.25, delay_bias_minutes: 18, summary: 'South Morning Fog · 1.8 km' },
  { zone_id: 'UBL', zone_name: 'Hubballi Jn', region: 'South-West', lat: 15.3458, lng: 75.1494, preset_id: 'clear', visibility_km: 9.8, temperature_c: 25, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear Coastal · 9.8 km' },
  { zone_id: 'VSG', zone_name: 'Vasco Da Gama', region: 'Konkan', lat: 15.3989, lng: 73.8117, preset_id: 'clear', visibility_km: 9.8, temperature_c: 28, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear Coastal · 9.8 km' },
  { zone_id: 'CSMT', zone_name: 'Mumbai CSMT', region: 'West', lat: 18.9398, lng: 72.8355, preset_id: 'clear', visibility_km: 9.2, temperature_c: 27, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear · 9.2 km' },
  { zone_id: 'NGP', zone_name: 'Nagpur', region: 'Central', lat: 21.1519, lng: 79.0888, preset_id: 'clear', visibility_km: 9.5, temperature_c: 23, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear · 9.5 km' },
  { zone_id: 'BPL', zone_name: 'Bhopal Jn', region: 'Central', lat: 23.2683, lng: 77.4134, preset_id: 'clear', visibility_km: 7.5, temperature_c: 20, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear · 7.5 km' },
  { zone_id: 'JP', zone_name: 'Jaipur', region: 'West', lat: 26.9196, lng: 75.7878, preset_id: 'clear', visibility_km: 8.5, temperature_c: 18, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear · 8.5 km' },
  { zone_id: 'ADI', zone_name: 'Ahmedabad', region: 'West', lat: 23.0268, lng: 72.6009, preset_id: 'clear', visibility_km: 9.5, temperature_c: 24, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear · 9.5 km' },
  { zone_id: 'PUNE', zone_name: 'Pune Jn', region: 'West', lat: 18.5289, lng: 73.8744, preset_id: 'clear', visibility_km: 9.8, temperature_c: 25, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear · 9.8 km' },
  { zone_id: 'ERS', zone_name: 'Ernakulam Jn', region: 'South', lat: 9.9679, lng: 76.2903, preset_id: 'moderate_delay', visibility_km: 6.0, temperature_c: 27.5, weather_code: 51, precipitation_mm: 0.2, disruption_factor: 1.1, delay_bias_minutes: 10, summary: 'Coastal Haze · 6.0 km' },
  { zone_id: 'TVC', zone_name: 'Thiruvananthapuram', region: 'South', lat: 8.4875, lng: 76.9525, preset_id: 'clear', visibility_km: 9.5, temperature_c: 28, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear · 9.5 km' },
  { zone_id: 'BBS', zone_name: 'Bhubaneswar', region: 'East Coast', lat: 20.2669, lng: 85.8436, preset_id: 'clear', visibility_km: 8.8, temperature_c: 24.5, weather_code: 0, precipitation_mm: 0, disruption_factor: 1.0, delay_bias_minutes: 0, summary: 'Clear · 8.8 km' },
];

export function loadMockCheckins(): Record<string, { station_code: string; delay_minutes: number; observed_at: string }> {
  try {
    const raw = sessionStorage.getItem(MOCK_CHECKINS_KEY);
    if (raw) return JSON.parse(raw);
  } catch {
    // Ignore storage issues
  }
  return {};
}

function saveMockCheckin(trainId: string, stationCode: string, delayMinutes: number, observedAt: string) {
  const existing = loadMockCheckins();
  existing[trainId.toUpperCase()] = {
    station_code: stationCode,
    delay_minutes: delayMinutes,
    observed_at: observedAt,
  };
  try {
    sessionStorage.setItem(MOCK_CHECKINS_KEY, JSON.stringify(existing));
  } catch {
    // Ignore storage issues
  }
}

function parseHhmmMin(hhmm: string, day: number): number | null {
  if (!hhmm || !hhmm.includes(':')) return null;
  const [h, m] = hhmm.split(':').map(Number);
  if (!Number.isFinite(h) || !Number.isFinite(m)) return null;
  return Math.max(0, day - 1) * 1440 + h * 60 + m;
}

function minsToHhmm(totalMin: number): string {
  const m = ((totalMin % 1440) + 1440) % 1440;
  return `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
}

function formatDays(mask: string): string {
  if (mask === '1111111') return 'Daily (1111111)';
  return WEEKDAYS.filter((_, i) => mask[i] === '1').join('·') || 'Daily';
}

function nearestZone(zones: WeatherZoneItem[], lat: number, lng: number): WeatherZoneItem {
  let best = zones[0];
  let bestD = Number.POSITIVE_INFINITY;
  for (const z of zones) {
    const d = haversineKm(lat, lng, z.lat, z.lng);
    if (d < bestD) {
      bestD = d;
      best = z;
    }
  }
  return best;
}

export async function getMockWeatherGrid(): Promise<WeatherGridResponse> {
  return {
    status: 'OK',
    source: 'OPEN_METEO_LIVE',
    synced_at: new Date().toISOString(),
    zones: DEFAULT_ZONES,
  };
}

export async function getMockNationalFleet(params: {
  simTimeIso?: string;
  weatherMode?: 'LIVE_GRID' | 'ADMIN_OVERRIDE';
  adminWeather: AdminWeatherConfig;
  trainType?: string;
  search?: string;
  limit?: number;
}): Promise<NationalFleetResponse> {
  const dataset = await loadIndiaRailData();
  const refDate = params.simTimeIso ? new Date(params.simTimeIso) : new Date();
  // Convert to IST wall-clock components
  const istMs = refDate.getTime() + 330 * 60_000;
  const istDate = new Date(istMs);
  const wd = (istDate.getUTCDay() + 6) % 7; // 0=Mon..6=Sun
  const nowMin = istDate.getUTCHours() * 60 + istDate.getUTCMinutes();
  const curHour = istDate.getUTCHours();

  const depCounts = new Array<number>(24).fill(0);
  const actCounts = new Array<number>(24).fill(0);
  let scheduledToday = 0;
  const lifecycleEvents: LifecycleEventItem[] = [];

  const activeItems: Array<{
    tid: string;
    name: string;
    type: string;
    days: string;
    orig: string;
    dest: string;
    curCode: string;
    curName: string;
    nxtCode: string;
    nxtName: string;
    lat: number;
    lng: number;
    progress: number;
    schedSpd: number;
    etaMin: number;
    projExit: number;
    midLat: number;
    midLng: number;
    isNewlyDeparted: boolean;
    depHhmm: string;
    arrHhmm: string;
  }> = [];

  for (const t of dataset.trains) {
    if (t.stops.length < 2) continue;
    const mask = t.days && t.days.length === 7 ? t.days : '1111111';
    const lastStop = t.stops[t.stops.length - 1];
    const firstMin =
      parseHhmmMin(t.stops[0][2] || t.stops[0][1], t.stops[0][3] || 1) ?? 8 * 60;
    const endMin =
      parseHhmmMin(lastStop[1] || lastStop[2], lastStop[3] || 1) ?? firstMin + Math.max(60, t.durM);
    const span = Math.max(0, Math.floor(endMin / 1440));
    const origCode = dataset.stations[t.stops[0][0]]?.c ?? 'IND';
    const destCode = dataset.stations[lastStop[0]]?.c ?? 'IND';

    if (mask[wd] === '1') {
      scheduledToday += 1;
      const sh = Math.floor((firstMin % 1440) / 60);
      depCounts[sh] += 1;
    }

    for (let h = 0; h < 24; h++) {
      const sample = h * 60 + 30;
      for (let dOff = 0; dOff <= span; dOff++) {
        if (mask[(wd - dOff + 7) % 7] !== '1') continue;
        if (firstMin <= sample + dOff * 1440 && sample + dOff * 1440 <= endMin) {
          actCounts[h] += 1;
          break;
        }
      }
    }

    for (let dOff = 0; dOff <= span; dOff++) {
      if (mask[(wd - dOff + 7) % 7] !== '1') continue;
      const elapsed = nowMin + dOff * 1440;
      if (elapsed > endMin && elapsed - endMin <= 15) {
        lifecycleEvents.push({
          train_id: t.num.toUpperCase(),
          train_name: t.name,
          station_code: destCode,
          time_hhmm: minsToHhmm(endMin),
          event: 'COMPLETED',
        });
      }
      if (elapsed < firstMin || elapsed > endMin) continue;

      const isNew = elapsed - firstMin <= 15;
      if (isNew) {
        lifecycleEvents.push({
          train_id: t.num.toUpperCase(),
          train_name: t.name,
          station_code: origCode,
          time_hhmm: minsToHhmm(firstMin),
          event: 'SPAWNED',
        });
      }

      const frac = Math.max(0, Math.min(0.999, (elapsed - firstMin) / Math.max(1, endMin - firstMin)));
      const sIdx = Math.min(t.stops.length - 2, Math.floor(frac * (t.stops.length - 1)));
      const sA = dataset.stations[t.stops[sIdx][0]];
      const sB = dataset.stations[t.stops[sIdx + 1][0]];
      if (!sA || !sB) break;
      const localT = frac * (t.stops.length - 1) - sIdx;
      const lat = Number((sA.la + (sB.la - sA.la) * localT).toFixed(4));
      const lng = Number((sA.ln + (sB.ln - sA.ln) * localT).toFixed(4));
      const totalKm = haversineKm(
        dataset.stations[t.stops[0][0]]?.la ?? sA.la,
        dataset.stations[t.stops[0][0]]?.ln ?? sA.ln,
        dataset.stations[lastStop[0]]?.la ?? sB.la,
        dataset.stations[lastStop[0]]?.ln ?? sB.ln
      );
      const schedSpd = Math.max(36, Math.min(110, Math.round((totalKm * 1.2) / Math.max(0.5, (endMin - firstMin) / 60))));

      activeItems.push({
        tid: t.num.toUpperCase(),
        name: t.name,
        type: t.type || 'Exp',
        days: mask,
        orig: origCode,
        dest: destCode,
        curCode: sA.c,
        curName: sA.n,
        nxtCode: sB.c,
        nxtName: sB.n,
        lat,
        lng,
        progress: Number((frac * 100).toFixed(1)),
        schedSpd,
        etaMin: Math.max(5, Math.round((1 - localT) * 24)),
        projExit: elapsed + Math.round((1 - localT) * 24),
        midLat: Number(((sA.la + sB.la) / 2).toFixed(4)),
        midLng: Number(((sA.ln + sB.ln) / 2).toFixed(4)),
        isNewlyDeparted: isNew,
        depHhmm: minsToHhmm(firstMin),
        arrHhmm: minsToHhmm(endMin),
      });
      break;
    }
  }

  // Group segments to find Congestion / Headway Hotspots
  const bySec = new Map<string, typeof activeItems>();
  for (const item of activeItems) {
    const key = `${item.curCode}-${item.nxtCode}`;
    const arr = bySec.get(key) ?? [];
    arr.push(item);
    bySec.set(key, arr);
  }

  const useOverride = params.weatherMode === 'ADMIN_OVERRIDE';
  const hotspots: CongestionHotspotItem[] = [];
  const congestedByTrain = new Map<string, { severity: 'MODERATE' | 'SEVERE'; gap: number; cascade: number }>();

  for (const [secKey, members] of bySec.entries()) {
    if (members.length < 2) continue;
    const sorted = [...members].sort((a, b) => a.projExit - b.projExit);
    let minGap = 999;
    for (let i = 0; i < sorted.length - 1; i++) {
      minGap = Math.min(minGap, Math.max(0, Math.round(sorted[i + 1].projExit - sorted[i].projExit)));
    }
    if (minGap > 12) continue;
    const severe = minGap <= 6 || sorted.length >= 4;
    const severity: 'MODERATE' | 'SEVERE' = severe ? 'SEVERE' : 'MODERATE';
    const cascade = Math.min(28, 6 + (sorted.length - 1) * 3 + (severe ? 4 : 0));
    const zone = nearestZone(DEFAULT_ZONES, sorted[0].midLat, sorted[0].midLng);

    hotspots.push({
      section_key: secKey,
      from_station: sorted[0].curCode,
      to_station: sorted[0].nxtCode,
      from_name: sorted[0].curName,
      to_name: sorted[0].nxtName,
      midpoint_lat: sorted[0].midLat,
      midpoint_lng: sorted[0].midLng,
      overlapping_trains: sorted.length,
      train_ids: sorted.slice(0, 6).map((m) => m.tid),
      min_headway_minutes: minGap,
      cascade_delay_minutes: cascade,
      severity,
      weather_summary: useOverride ? params.adminWeather.weather_summary : zone.summary,
    });
    for (const m of sorted) {
      congestedByTrain.set(m.tid, { severity, gap: minGap, cascade });
    }
  }

  hotspots.sort((a, b) => (a.severity === b.severity ? b.overlapping_trains - a.overlapping_trains : a.severity === 'SEVERE' ? -1 : 1));

  const checkins = loadMockCheckins();
  const cleanSearch = (params.search ?? '').trim().toLowerCase();
  const cleanType = (params.trainType ?? '').trim().toLowerCase();

  let movingSlow = 0;
  let threatened = 0;
  const rows: NationalFleetTrainItem[] = [];

  for (const item of activeItems) {
    const zone = nearestZone(DEFAULT_ZONES, item.lat, item.lng);
    const preset: ScenarioPresetId = useOverride ? params.adminWeather.preset_id : zone.preset_id;
    const baseDelay = useOverride ? params.adminWeather.initial_delay_minutes : zone.delay_bias_minutes;
    const cong = congestedByTrain.get(item.tid);
    const chk = checkins[item.tid];
    const totalDelay = Math.max(baseDelay + (cong?.cascade ?? 0), chk?.delay_minutes ?? 0);

    let speed = item.schedSpd;
    let pace: PaceStatus = 'NORMAL';
    if (preset === 'severe_fog') {
      speed = Math.max(22, Math.round(item.schedSpd * 0.39));
      pace = 'FOG_CRAWL';
    } else if (preset === 'winter_fog' || cong || totalDelay >= 15) {
      speed = Math.max(32, Math.round(item.schedSpd * 0.66));
      pace = 'SLOW';
    } else if (preset === 'clear' && totalDelay <= 3) {
      speed = Math.min(125, item.schedSpd + 3);
      pace = 'FAST';
    }

    const risk: RiskBand =
      cong?.severity === 'SEVERE' || totalDelay >= 35
        ? 'HIGH_RISK'
        : cong?.severity === 'MODERATE' || totalDelay >= 15
          ? 'AT_RISK'
          : 'SAFE';

    if (pace === 'SLOW' || pace === 'FOG_CRAWL') movingSlow += 1;
    if (risk === 'AT_RISK' || risk === 'HIGH_RISK') threatened += 1;

    if (cleanType && cleanType !== 'all' && item.type.toLowerCase() !== cleanType) continue;
    if (
      cleanSearch &&
      !item.tid.toLowerCase().includes(cleanSearch) &&
      !item.name.toLowerCase().includes(cleanSearch) &&
      !item.curCode.toLowerCase().includes(cleanSearch) &&
      !item.nxtCode.toLowerCase().includes(cleanSearch)
    ) {
      continue;
    }

    rows.push({
      train_id: item.tid,
      train_name: item.name,
      train_type: item.type,
      days_mask: item.days,
      days_label: formatDays(item.days),
      origin_station: item.orig,
      destination_station: item.dest,
      route_label: `${item.orig} → ${item.dest}`,
      current_lat: item.lat,
      current_lng: item.lng,
      current_station_code: item.curCode,
      current_station_name: item.curName,
      next_station_code: item.nxtCode,
      next_station_name: item.nxtName,
      current_segment: `${item.curCode} - ${item.nxtCode}`,
      progress_pct: item.progress,
      speed_kmh: speed,
      scheduled_speed_kmh: item.schedSpd,
      pace_status: pace,
      delay_minutes_p50: totalDelay,
      eta_next_stop_min: item.etaMin,
      geo_weather_summary: useOverride ? params.adminWeather.weather_summary : zone.summary,
      geo_weather_preset: preset,
      headway_gap_minutes: cong?.gap ?? null,
      congestion_severity: cong?.severity ?? 'NONE',
      risk_band: risk,
      has_live_checkin: Boolean(chk),
      checkin_station_code: chk?.station_code ?? null,
      is_newly_departed: item.isNewlyDeparted,
      is_custom: false,
      scheduled_departure_hhmm: item.depHhmm,
      scheduled_arrival_hhmm: item.arrHhmm,
    });
  }

  rows.sort((a, b) => {
    const score = (x: NationalFleetTrainItem) =>
      (x.is_newly_departed ? -60 : 0) +
      (x.risk_band === 'HIGH_RISK' ? -40 : x.risk_band === 'AT_RISK' ? -20 : 0) +
      (x.congestion_severity === 'SEVERE' ? -30 : 0) +
      (x.has_live_checkin ? -25 : 0);
    return score(a) - score(b);
  });

  const limit = params.limit ?? 120;
  const shown = rows.slice(0, limit);
  const hourlyBuckets: HourlyScheduleBucket[] = depCounts.map((d, h) => ({
    hour: h,
    label: `${String(h).padStart(2, '0')}:00`,
    departing_count: d,
    active_en_route_count: actCounts[h],
  }));
  const spawned = lifecycleEvents.filter((e) => e.event === 'SPAWNED');
  const completed = lifecycleEvents.filter((e) => e.event === 'COMPLETED');

  return {
    status: 'OK',
    source_type: 'SCHEDULE_GEO_SIMULATION',
    weather_mode: params.weatherMode ?? 'LIVE_GRID',
    reference_time_ist: refDate.toISOString(),
    weekday: WEEKDAYS[wd],
    summary: {
      total_timetable_trains: dataset.trains.length,
      scheduled_today_count: scheduledToday,
      active_now_count: activeItems.length,
      departing_this_hour: depCounts[curHour] ?? 0,
      shown_trains_count: shown.length,
      moving_slow_count: movingSlow,
      congestion_hotspots_count: hotspots.length,
      threatened_connections_count: threatened,
      active_checkin_count: Object.keys(checkins).length,
      newly_departed_count: spawned.length,
      recently_completed_count: completed.length,
    },
    hourly_buckets: hourlyBuckets,
    weather_grid: await getMockWeatherGrid(),
    congestion_hotspots: hotspots.slice(0, 12),
    lifecycle_events: [...spawned.slice(0, 6), ...completed.slice(0, 6)],
    trains: shown,
  };
}

export async function getMockNationalTrainDetail(
  trainId: string,
  adminWeather: AdminWeatherConfig,
  weatherMode: 'LIVE_GRID' | 'ADMIN_OVERRIDE' = 'LIVE_GRID'
): Promise<FleetTrainStatus> {
  const dataset = await loadIndiaRailData();
  const clean = trainId.trim().toUpperCase();
  const train = dataset.trains.find((t) => t.num.toUpperCase() === clean);
  if (!train || train.stops.length < 2) {
    throw new Error(`Train ${clean} was not found in the timetable dataset.`);
  }

  const nowMs = Date.now();
  const stopsData = train.stops.map((s) => dataset.stations[s[0]]).filter(Boolean);
  const firstSt = stopsData[0];
  const lastSt = stopsData[stopsData.length - 1];
  const worstZone = stopsData.reduce((best, st) => {
    const z = nearestZone(DEFAULT_ZONES, st.la, st.ln);
    return z.disruption_factor > best.disruption_factor ? z : best;
  }, DEFAULT_ZONES[0]);

  const useOverride = weatherMode === 'ADMIN_OVERRIDE';
  const delayMin = useOverride ? adminWeather.initial_delay_minutes : worstZone.delay_bias_minutes;
  const preset = useOverride ? adminWeather.preset_id : worstZone.preset_id;
  const schedSpeed = 68;
  const curSpeed = preset === 'severe_fog' ? 28 : preset === 'winter_fog' ? 44 : schedSpeed;
  const pace: PaceStatus = preset === 'severe_fog' ? 'FOG_CRAWL' : preset === 'winter_fog' ? 'SLOW' : 'FAST';

  const sections: StationPropagation[] = train.stops.map((st, idx) => {
    const stObj = dataset.stations[st[0]];
    const tMs = nowMs + idx * 35 * 60_000;
    const isFog = stObj.la >= 22.0 && (preset === 'winter_fog' || preset === 'severe_fog');
    return {
      station_code: stObj.c,
      station_name: stObj.n,
      scheduled_arrival: new Date(tMs).toISOString(),
      predicted_p10: new Date(tMs + Math.max(0, delayMin - 5) * 60_000).toISOString(),
      predicted_p50: new Date(tMs + delayMin * 60_000).toISOString(),
      predicted_p90: new Date(tMs + (delayMin + 14) * 60_000).toISOString(),
      dwell_minutes: idx === 0 || idx === train.stops.length - 1 ? 0 : 2,
      delay_minutes_p50: delayMin,
      is_disrupted: isFog,
      lat: stObj.la,
      lng: stObj.ln,
      is_major_stop: true,
    };
  });

  const curSec = sections[Math.min(1, sections.length - 1)];
  const nxtSec = sections[Math.min(2, sections.length - 1)];
  const lastSec = sections[sections.length - 1];

  return {
    train_id: clean,
    train_name: train.name,
    train_type: train.type || 'Exp',
    origin_station: firstSt.c,
    destination_station: lastSt.c,
    route_label: `${firstSt.c} → ${lastSt.c}`,
    current_lat: curSec.lat ?? firstSt.la,
    current_lng: curSec.lng ?? firstSt.ln,
    current_station_code: curSec.station_code,
    current_station_name: curSec.station_name,
    next_station_code: nxtSec.station_code,
    next_station_name: nxtSec.station_name,
    current_segment: `${curSec.station_code} - ${nxtSec.station_code}`,
    progress_pct: 32,
    speed_kmh: curSpeed,
    scheduled_speed_kmh: schedSpeed,
    speed_delta_pct: Math.round(((curSpeed - schedSpeed) / schedSpeed) * 100),
    pace_status: pace,
    delay_minutes_p50: delayMin,
    scheduled_arrival: lastSec.scheduled_arrival,
    eta_p10: lastSec.predicted_p10,
    eta_p50: lastSec.predicted_p50,
    eta_p90: lastSec.predicted_p90,
    risk_band: delayMin >= 35 ? 'HIGH_RISK' : delayMin >= 15 ? 'AT_RISK' : 'SAFE',
    connection_is_demo: false,
    is_in_fog_zone: preset === 'winter_fog' || preset === 'severe_fog',
    is_custom: false,
    drivers: [
      {
        factor: 'Location Geo-Weather',
        impact_label: useOverride ? adminWeather.weather_summary : worstZone.summary,
        description: 'Open-Meteo spatial weather along route coordinates.',
      },
      {
        factor: 'Delay & Headway Impact',
        impact_label: `+${delayMin} min`,
        description: `Across ${sections.length} scheduled halts.`,
      },
    ],
    sections,
  };
}

export async function submitMockCheckin(
  trainId: string,
  payload: TrainCheckinRequest
): Promise<TrainCheckinResponse> {
  const dataset = await loadIndiaRailData();
  const cleanTrain = trainId.trim().toUpperCase();
  let code = (payload.station_code ?? '').trim().toUpperCase();
  let name = code;
  let distKm = 0;
  let stLat = 21.15;
  let stLng = 79.08;

  if (code) {
    const found = dataset.byCode.get(code);
    if (found) {
      name = found.n;
      stLat = found.la;
      stLng = found.ln;
    }
  } else if (payload.lat != null && payload.lng != null) {
    let bestD = Number.POSITIVE_INFINITY;
    const train = dataset.trains.find((t) => t.num.toUpperCase() === cleanTrain);
    const pool = train
      ? train.stops.map((s) => dataset.stations[s[0]]).filter(Boolean)
      : dataset.stations;
    for (const st of pool) {
      const d = haversineKm(payload.lat, payload.lng, st.la, st.ln);
      if (d < bestD) {
        bestD = d;
        code = st.c;
        name = st.n;
        stLat = st.la;
        stLng = st.ln;
      }
    }
    distKm = Number(bestD.toFixed(2));
  }

  const obs = payload.observed_at ?? new Date().toISOString();
  saveMockCheckin(cleanTrain, code || 'HYB', payload.reported_delay_minutes, obs);
  const zone = nearestZone(DEFAULT_ZONES, stLat, stLng);

  return {
    status: 'RECORDED',
    train_id: cleanTrain,
    snapped_station_code: code || 'HYB',
    snapped_station_name: name || 'Station',
    snap_distance_km: distKm,
    reported_delay_minutes: payload.reported_delay_minutes,
    observed_at: obs,
    zone_weather_summary: zone.summary,
    privacy_note: 'Location snapped to station code; raw coordinates were not stored.',
  };
}

export async function compareMockCorridorTrains(
  originStation: string,
  destinationStation: string,
  journeyDate: string,
  limit = 8
): Promise<JourneyCompareResponse> {
  const dataset = await loadIndiaRailData();
  const orig = originStation.trim().toUpperCase();
  const dest = destinationStation.trim().toUpperCase();
  const results: TrainFogOption[] = [];

  for (const t of dataset.trains) {
    let oi = -1;
    let di = -1;
    for (let i = 0; i < t.stops.length; i++) {
      const st = dataset.stations[t.stops[i][0]];
      if (!st) continue;
      if (st.c === orig && oi === -1) oi = i;
      if (st.c === dest && oi !== -1 && i > oi) {
        di = i;
        break;
      }
    }
    if (oi === -1 || di === -1) continue;

    let worstScore = 0;
    let minVis = 10.0;
    let peakCode = orig;
    let peakName = dataset.stations[t.stops[oi][0]]?.n ?? orig;
    let peakTime = t.stops[oi][2] || '08:00';
    for (let i = oi; i <= di; i++) {
      const st = dataset.stations[t.stops[i][0]];
      if (!st) continue;
      const hh = Number((t.stops[i][1] || t.stops[i][2] || '08:00').split(':')[0]);
      const isEarly = hh >= 2 && hh <= 7;
      const vis = st.la >= 24.5 && isEarly ? 0.3 : isEarly ? 1.8 : 9.0;
      const sc = st.la >= 24.5 && isEarly ? 65 : isEarly ? 24 : 5;
      if (vis < minVis) minVis = vis;
      if (sc > worstScore) {
        worstScore = sc;
        peakCode = st.c;
        peakName = st.n;
        peakTime = t.stops[i][1] || t.stops[i][2] || '08:00';
      }
    }
    const depHhmm = t.stops[oi][2] || t.stops[oi][1] || '08:00';
    const arrHhmm = t.stops[di][1] || t.stops[di][2] || '18:00';
    results.push({
      train_id: t.num.toUpperCase(),
      train_name: t.name,
      train_type: t.type || 'Exp',
      origin_station: orig,
      destination_station: dest,
      departure_hhmm: depHhmm,
      arrival_hhmm: arrHhmm,
      days_label: t.days === '1111111' ? 'Daily' : 'Scheduled',
      runs_on_date: true,
      fog_exposure_score: worstScore,
      min_visibility_km: minVis,
      peak_fog_station: peakCode,
      peak_fog_station_name: peakName,
      peak_fog_time_hhmm: peakTime,
      peak_fog_summary:
        worstScore >= 50
          ? `Dense Fog · ${minVis.toFixed(1)} km`
          : worstScore >= 20
            ? `Morning Mist · ${minVis.toFixed(1)} km`
            : `Clear · ${minVis.toFixed(1)} km`,
      fog_risk_label:
        worstScore >= 50
          ? 'DENSE FOG RISK'
          : worstScore >= 20
            ? 'MORNING/NIGHT MIST'
            : 'LOW FOG EXPOSURE',
      recommended_delay_minutes: worstScore >= 50 ? 28 : worstScore >= 20 ? 12 : 0,
      weather_source: 'OPEN_METEO_HOURLY',
      is_best_pick: false,
    });
    if (results.length >= Math.max(limit, 8)) break;
  }

  results.sort((a, b) => a.fog_exposure_score - b.fog_exposure_score || b.min_visibility_km - a.min_visibility_km);
  if (results[0]) results[0].is_best_pick = true;
  return {
    status: 'OK',
    origin_station: orig,
    destination_station: dest,
    journey_date: journeyDate,
    trains: results.slice(0, limit),
    note: 'Ranked by hourly visibility, dew-point & humidity at crossing times.',
  };
}
