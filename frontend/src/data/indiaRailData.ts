export interface IndiaStation {
  c: string; // code
  n: string; // name
  la: number; // lat
  ln: number; // lng
  s: string; // state
}

export interface IndiaTrain {
  num: string;
  name: string;
  from: string;
  to: string;
  dep: string;
  arr: string;
  durM: number;
  type: string;
  stops: number[]; // indices into stations array
}

export interface IndiaRailDataset {
  stations: IndiaStation[];
  byCode: Map<string, IndiaStation>;
  indexByCode: Map<string, number>;
  trains: IndiaTrain[];
}

let datasetPromise: Promise<IndiaRailDataset> | null = null;
let cachedDataset: IndiaRailDataset | null = null;

export function getCachedStationCoords(code: string): { lat: number; lng: number } | null {
  if (!cachedDataset) return null;
  const st = cachedDataset.byCode.get(code.trim().toUpperCase());
  return st ? { lat: st.la, lng: st.ln } : null;
}

export async function loadIndiaRailData(): Promise<IndiaRailDataset> {
  if (cachedDataset) return cachedDataset;
  if (datasetPromise) return datasetPromise;

  datasetPromise = (async () => {
    const [stRes, trRes] = await Promise.all([
      fetch('/data/indian_stations.json'),
      fetch('/data/indian_trains.json'),
    ]);

    if (!stRes.ok || !trRes.ok) {
      throw new Error('Failed to load All-India railway stations dataset.');
    }

    const stations = (await stRes.json()) as IndiaStation[];
    const trains = (await trRes.json()) as IndiaTrain[];

    const byCode = new Map<string, IndiaStation>();
    const indexByCode = new Map<string, number>();
    stations.forEach((st, idx) => {
      byCode.set(st.c, st);
      indexByCode.set(st.c, idx);
    });

    cachedDataset = { stations, byCode, indexByCode, trains };
    return cachedDataset;
  })();

  return datasetPromise;
}

export function haversineKm(lat1: number, lng1: number, lat2: number, lng2: number): number {
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const R = 6371;
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) ** 2;
  return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

export function searchIndianStations(
  dataset: IndiaRailDataset,
  query: string,
  limit = 20
): IndiaStation[] {
  const q = query.trim().toUpperCase();
  if (!q) {
    const featured = ['NDLS', 'CSMT', 'HWH', 'MAS', 'SBC', 'HYB', 'SC', 'VSKP', 'BZA', 'PUNE', 'ADI', 'JP', 'LKO', 'PNBE'];
    return featured
      .map((c) => dataset.byCode.get(c))
      .filter((s): s is IndiaStation => Boolean(s));
  }

  const exactCode: IndiaStation[] = [];
  const startsCode: IndiaStation[] = [];
  const startsName: IndiaStation[] = [];
  const containsName: IndiaStation[] = [];

  for (const st of dataset.stations) {
    const nameUpper = st.n.toUpperCase();
    if (st.c === q) {
      exactCode.push(st);
    } else if (st.c.startsWith(q)) {
      startsCode.push(st);
    } else if (nameUpper.startsWith(q)) {
      startsName.push(st);
    } else if (nameUpper.includes(q) || st.c.includes(q)) {
      containsName.push(st);
    }
    if (exactCode.length + startsCode.length + startsName.length >= limit * 2) break;
  }

  return [...exactCode, ...startsCode, ...startsName, ...containsName].slice(0, limit);
}

export function findTrainsForCorridor(
  dataset: IndiaRailDataset,
  fromCode: string,
  toCode: string,
  limit = 12
): Array<{ train: IndiaTrain; fromStopIdx: number; toStopIdx: number }> {
  const fromIdx = dataset.indexByCode.get(fromCode.trim().toUpperCase());
  const toIdx = dataset.indexByCode.get(toCode.trim().toUpperCase());
  if (fromIdx === undefined || toIdx === undefined) return [];

  const matches: Array<{ train: IndiaTrain; fromStopIdx: number; toStopIdx: number }> = [];
  for (const tr of dataset.trains) {
    const i1 = tr.stops.indexOf(fromIdx);
    if (i1 === -1) continue;
    const i2 = tr.stops.indexOf(toIdx, i1 + 1);
    if (i2 === -1) continue;
    matches.push({ train: tr, fromStopIdx: i1, toStopIdx: i2 });
  }

  // Prefer Express / SF / Rajdhani / Shatabdi / Duronto trains first
  const priorityTypes = new Set(['Raj', 'Shtb', 'Drnt', 'SF', 'Exp', 'JShtb', 'GR', 'SKr', 'Mail']);
  matches.sort((a, b) => {
    const ap = priorityTypes.has(a.train.type) ? 0 : 1;
    const bp = priorityTypes.has(b.train.type) ? 0 : 1;
    if (ap !== bp) return ap - bp;
    return a.train.durM - b.train.durM;
  });

  return matches.slice(0, limit);
}

export function resolveJourneyStations(
  dataset: IndiaRailDataset,
  trainId: string,
  fromCode: string,
  toCode: string
): {
  stations: IndiaStation[];
  matchedTrain: IndiaTrain | null;
  corridorTrains: Array<{ train: IndiaTrain; fromStopIdx: number; toStopIdx: number }>;
} {
  const cleanFrom = fromCode.trim().toUpperCase();
  const cleanTo = toCode.trim().toUpperCase();
  const cleanTrain = trainId.trim().toUpperCase();

  const corridorTrains = findTrainsForCorridor(dataset, cleanFrom, cleanTo, 15);
  const exactTrainMatch = corridorTrains.find((m) => m.train.num.toUpperCase() === cleanTrain);
  const chosenMatch = exactTrainMatch ?? corridorTrains[0] ?? null;

  if (chosenMatch) {
    const slice = chosenMatch.train.stops.slice(chosenMatch.fromStopIdx, chosenMatch.toStopIdx + 1);
    return {
      stations: slice.map((idx) => dataset.stations[idx]).filter(Boolean),
      matchedTrain: chosenMatch.train,
      corridorTrains,
    };
  }

  // Fallback: if no direct train exists in DataMeet between those two stations,
  // build a real geographic railway corridor from all 8,697 stations between Origin & Destination
  const origin = dataset.byCode.get(cleanFrom);
  const dest = dataset.byCode.get(cleanTo);
  if (!origin || !dest) {
    return { stations: [], matchedTrain: null, corridorTrains: [] };
  }

  const totalDist = Math.max(1, haversineKm(origin.la, origin.ln, dest.la, dest.ln));
  const corridorWidthKm = Math.min(45, Math.max(12, totalDist * 0.06));

  // Compute perpendicular distance to segment origin->dest in approximate km
  const cosLat = Math.cos(((origin.la + dest.la) / 2) * (Math.PI / 180));
  const ax = origin.ln * 111.32 * cosLat;
  const ay = origin.la * 110.57;
  const bx = dest.ln * 111.32 * cosLat;
  const by = dest.la * 110.57;
  const abx = bx - ax;
  const aby = by - ay;
  const abLenSq = abx * abx + aby * aby || 1;

  const along: Array<{ st: IndiaStation; t: number }> = [];
  for (const st of dataset.stations) {
    if (st.c === origin.c || st.c === dest.c) continue;
    const px = st.ln * 111.32 * cosLat;
    const py = st.la * 110.57;
    const t = ((px - ax) * abx + (py - ay) * aby) / abLenSq;
    if (t <= 0.01 || t >= 0.99) continue;
    const projX = ax + t * abx;
    const projY = ay + t * aby;
    const perpDist = Math.hypot(px - projX, py - projY);
    if (perpDist <= corridorWidthKm) {
      along.push({ st, t });
    }
  }

  along.sort((a, b) => a.t - b.t);

  // Sample evenly if dense so route stays realistic (up to ~40 stations)
  const picked: IndiaStation[] = [origin];
  const step = Math.max(1, Math.floor(along.length / 36));
  for (let i = 0; i < along.length; i += step) {
    const candidate = along[i].st;
    const prev = picked[picked.length - 1];
    if (haversineKm(prev.la, prev.ln, candidate.la, candidate.ln) >= 12) {
      picked.push(candidate);
    }
  }
  if (picked[picked.length - 1].c !== dest.c) {
    picked.push(dest);
  }

  return {
    stations: picked,
    matchedTrain: null,
    corridorTrains: [],
  };
}
