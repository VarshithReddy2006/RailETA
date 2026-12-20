export interface IndiaStation {
  c: string; // code
  n: string; // name
  la: number; // lat
  ln: number; // lng
  s: string; // state
}

// Tuple: [stationIndex, arrHHMM, depHHMM, day]
export type RawTrainStop = [number, string, string, number];

export interface IndiaTrain {
  num: string;
  name: string;
  type: string;
  days?: string;
  durM: number;
  stops: RawTrainStop[];
}

export interface ResolvedStop {
  station: IndiaStation;
  arr: string;
  dep: string;
  day: number;
}

export interface IndiaRailDataset {
  stations: IndiaStation[];
  byCode: Map<string, IndiaStation>;
  indexByCode: Map<string, number>;
  trains: IndiaTrain[];
}

// Major metro terminal hubs so "Hyderabad -> Goa" or "Hyderabad -> Tirupati"
// automatically finds trains starting from sister city terminals (SC, KCG, VSG, MAO, etc.)
const CITY_HUB_GROUPS: string[][] = [
  ['HYB', 'SC', 'KCG', 'LPI'],
  ['VSG', 'MAO', 'KRMI', 'THVM'],
  ['NDLS', 'DLI', 'NZM', 'ANVT', 'DEE'],
  ['CSMT', 'LTT', 'DR', 'BCT', 'MMCT', 'BDTS', 'PNVL'],
  ['MAS', 'MS', 'TBM'],
  ['HWH', 'SDAH', 'KOAA', 'SHM'],
  ['SBC', 'YPR', 'SMVB', 'KJM', 'BNC'],
];

const SEARCH_ALIASES: Record<string, string[]> = {
  GOA: ['MAO', 'VSG', 'KRMI', 'THVM'],
  HYDERABAD: ['HYB', 'SC', 'KCG'],
  BANGALORE: ['SBC', 'YPR', 'SMVB'],
  BENGALURU: ['SBC', 'YPR', 'SMVB'],
  DELHI: ['NDLS', 'NZM', 'DLI', 'ANVT'],
  MUMBAI: ['CSMT', 'LTT', 'MMCT', 'BDTS'],
  BOMBAY: ['CSMT', 'LTT', 'MMCT'],
  KOLKATA: ['HWH', 'SDAH', 'KOAA'],
  CALCUTTA: ['HWH', 'SDAH', 'KOAA'],
  CHENNAI: ['MAS', 'MS', 'TBM'],
  MADRAS: ['MAS', 'MS'],
  TIRUPATI: ['TPTY', 'RU'],
  VIZAG: ['VSKP'],
};

let datasetPromise: Promise<IndiaRailDataset> | null = null;
let cachedDataset: IndiaRailDataset | null = null;

export function getCachedStationCoords(code: string): { lat: number; lng: number } | null {
  if (!cachedDataset) return null;
  const st = cachedDataset.byCode.get(code.trim().toUpperCase());
  return st ? { lat: st.la, lng: st.ln } : null;
}

export function getHubCodes(code: string): string[] {
  const upper = code.trim().toUpperCase();
  const group = CITY_HUB_GROUPS.find((g) => g.includes(upper));
  return group ? [upper, ...group.filter((c) => c !== upper)] : [upper];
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
  limit = 16
): IndiaStation[] {
  const q = query.trim().toUpperCase();
  if (!q) {
    const featured = [
      'HYB',
      'SC',
      'KCG',
      'TPTY',
      'VSKP',
      'MAS',
      'MAO',
      'VSG',
      'NDLS',
      'CSMT',
      'HWH',
      'SBC',
      'PUNE',
      'BZA',
    ];
    return featured
      .map((c) => dataset.byCode.get(c))
      .filter((s): s is IndiaStation => Boolean(s));
  }

  const aliasCodes = SEARCH_ALIASES[q] ?? [];
  const aliasMatches = aliasCodes
    .map((c) => dataset.byCode.get(c))
    .filter((s): s is IndiaStation => Boolean(s));

  const exactCode: IndiaStation[] = [];
  const startsCode: IndiaStation[] = [];
  const startsName: IndiaStation[] = [];
  const containsNameOrState: IndiaStation[] = [];

  for (const st of dataset.stations) {
    const nameUpper = st.n.toUpperCase();
    const stateUpper = st.s.toUpperCase();
    if (st.c === q) {
      exactCode.push(st);
    } else if (st.c.startsWith(q)) {
      startsCode.push(st);
    } else if (nameUpper.startsWith(q)) {
      startsName.push(st);
    } else if (nameUpper.includes(q) || stateUpper.includes(q) || st.c.includes(q)) {
      containsNameOrState.push(st);
    }
  }

  const seen = new Set<string>();
  const combined: IndiaStation[] = [];
  for (const st of [
    ...aliasMatches,
    ...exactCode,
    ...startsCode,
    ...startsName,
    ...containsNameOrState,
  ]) {
    if (!seen.has(st.c)) {
      seen.add(st.c);
      combined.push(st);
      if (combined.length >= limit) break;
    }
  }
  return combined;
}

export interface TrainMatch {
  train: IndiaTrain;
  fromStopIdx: number;
  toStopIdx: number;
  isExactTerminal: boolean;
}

export function findTrainsForCorridor(
  dataset: IndiaRailDataset,
  fromCode: string,
  toCode: string,
  limit = 12
): TrainMatch[] {
  const fromHub = getHubCodes(fromCode);
  const toHub = getHubCodes(toCode);
  const fromIndices = new Set(
    fromHub.map((c) => dataset.indexByCode.get(c)).filter((x): x is number => x !== undefined)
  );
  const toIndices = new Set(
    toHub.map((c) => dataset.indexByCode.get(c)).filter((x): x is number => x !== undefined)
  );

  const exactFromIdx = dataset.indexByCode.get(fromCode.trim().toUpperCase());
  const exactToIdx = dataset.indexByCode.get(toCode.trim().toUpperCase());

  if (fromIndices.size === 0 || toIndices.size === 0) return [];

  const matches: TrainMatch[] = [];
  for (const tr of dataset.trains) {
    let i1 = -1;
    let i2 = -1;
    for (let i = 0; i < tr.stops.length; i++) {
      if (i1 === -1 && fromIndices.has(tr.stops[i][0])) {
        i1 = i;
      } else if (i1 !== -1 && toIndices.has(tr.stops[i][0])) {
        i2 = i;
        break;
      }
    }
    if (i1 !== -1 && i2 !== -1) {
      const isExactTerminal =
        tr.stops[i1][0] === exactFromIdx && tr.stops[i2][0] === exactToIdx;
      matches.push({ train: tr, fromStopIdx: i1, toStopIdx: i2, isExactTerminal });
    }
  }

  const priorityTypes = new Set(['Raj', 'Shtb', 'Drnt', 'SF', 'Exp', 'JShtb', 'GR', 'SKr', 'Mail']);
  matches.sort((a, b) => {
    if (a.isExactTerminal !== b.isExactTerminal) return a.isExactTerminal ? -1 : 1;
    const ap = priorityTypes.has(a.train.type) ? 0 : 1;
    const bp = priorityTypes.has(b.train.type) ? 0 : 1;
    if (ap !== bp) return ap - bp;
    return a.train.durM - b.train.durM;
  });

  return matches.slice(0, limit);
}

// Finds a real 1-transfer route across the 5,197-train graph when no direct train exists
function findOneTransferRoute(
  dataset: IndiaRailDataset,
  fromCode: string,
  toCode: string
): { stops: ResolvedStop[]; label: string } | null {
  const fromIdx = dataset.indexByCode.get(fromCode.trim().toUpperCase());
  const toIdx = dataset.indexByCode.get(toCode.trim().toUpperCase());
  if (fromIdx === undefined || toIdx === undefined) return null;

  // Map every station reachable directly from origin -> { train, iFrom, iHub }
  const reachableFromOrigin = new Map<
    number,
    { train: IndiaTrain; iFrom: number; iHub: number }
  >();

  for (const tr of dataset.trains) {
    const i1 = tr.stops.findIndex((s) => s[0] === fromIdx);
    if (i1 === -1) continue;
    for (let j = i1 + 1; j < tr.stops.length; j++) {
      const hubIdx = tr.stops[j][0];
      if (!reachableFromOrigin.has(hubIdx)) {
        reachableFromOrigin.set(hubIdx, { train: tr, iFrom: i1, iHub: j });
      }
    }
  }

  // Find a second train going from any reachable hub -> destination with minimum total stops
  let best: {
    leg1: { train: IndiaTrain; iFrom: number; iHub: number };
    leg2: { train: IndiaTrain; iHub: number; iTo: number };
    totalStops: number;
  } | null = null;

  for (const tr of dataset.trains) {
    const iTo = tr.stops.findIndex((s) => s[0] === toIdx);
    if (iTo <= 0) continue;
    for (let j = 0; j < iTo; j++) {
      const hubIdx = tr.stops[j][0];
      const leg1 = reachableFromOrigin.get(hubIdx);
      if (!leg1) continue;
      const totalStops = leg1.iHub - leg1.iFrom + (iTo - j);
      if (!best || totalStops < best.totalStops) {
        best = { leg1, leg2: { train: tr, iHub: j, iTo }, totalStops };
      }
    }
  }

  if (!best) return null;

  const leg1Stops = best.leg1.train.stops
    .slice(best.leg1.iFrom, best.leg1.iHub + 1)
    .map((s) => ({
      station: dataset.stations[s[0]],
      arr: s[1],
      dep: s[2],
      day: s[3],
    }));

  const leg2Stops = best.leg2.train.stops
    .slice(best.leg2.iHub + 1, best.leg2.iTo + 1)
    .map((s) => ({
      station: dataset.stations[s[0]],
      arr: s[1],
      dep: s[2],
      day: s[3] + (leg1Stops[leg1Stops.length - 1]?.day ?? 1) - 1,
    }));

  const hubStation = dataset.stations[best.leg1.train.stops[best.leg1.iHub][0]];
  return {
    stops: [...leg1Stops, ...leg2Stops],
    label: `${best.leg1.train.num} + ${best.leg2.train.num} (via ${hubStation.c})`,
  };
}

export function resolveJourneyStations(
  dataset: IndiaRailDataset,
  trainId: string,
  fromCode: string,
  toCode: string
): {
  stops: ResolvedStop[];
  matchedTrain: IndiaTrain | null;
  routeLabel: string | null;
  corridorTrains: TrainMatch[];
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
      stops: slice.map((s) => ({
        station: dataset.stations[s[0]],
        arr: s[1],
        dep: s[2],
        day: s[3],
      })),
      matchedTrain: chosenMatch.train,
      routeLabel: `${chosenMatch.train.num} · ${chosenMatch.train.name}`,
      corridorTrains,
    };
  }

  // Try real 1-transfer rail connection across the 5,197-train graph
  const oneTransfer = findOneTransferRoute(dataset, cleanFrom, cleanTo);
  if (oneTransfer && oneTransfer.stops.length >= 2) {
    return {
      stops: oneTransfer.stops,
      matchedTrain: null,
      routeLabel: oneTransfer.label,
      corridorTrains: [],
    };
  }

  // Last-resort geographic corridor fallback
  const origin = dataset.byCode.get(cleanFrom);
  const dest = dataset.byCode.get(cleanTo);
  if (!origin || !dest) {
    return { stops: [], matchedTrain: null, routeLabel: null, corridorTrains: [] };
  }

  return {
    stops: [
      { station: origin, arr: '', dep: '07:00', day: 1 },
      { station: dest, arr: '18:00', dep: '', day: 1 },
    ],
    matchedTrain: null,
    routeLabel: `${cleanFrom} → ${cleanTo}`,
    corridorTrains: [],
  };
}
