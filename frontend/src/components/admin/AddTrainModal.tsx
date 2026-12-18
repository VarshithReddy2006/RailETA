import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { CloudFog, Loader2, Train, X } from 'lucide-react';
import { ApiClientError } from '../../api/client';
import {
  findTrainsForCorridor,
  loadIndiaRailData,
  resolveJourneyStations,
  type IndiaRailDataset,
} from '../../data/indiaRailData';
import type { FleetStopInput, FleetTrainCreateRequest } from '../../types/api';
import { StationPicker } from '../common/StationPicker';

interface AddTrainModalProps {
  isOpen: boolean;
  onClose: () => void;
  onAddTrain: (payload: FleetTrainCreateRequest) => Promise<void>;
}

export function AddTrainModal({ isOpen, onClose, onAddTrain }: AddTrainModalProps) {
  const [dataset, setDataset] = useState<IndiaRailDataset | null>(null);
  const [origin, setOrigin] = useState('KCG');
  const [destination, setDestination] = useState('VSG');
  const [trainId, setTrainId] = useState('17603-Slip2');
  const [trainName, setTrainName] = useState('Kacheguda-Vasco Prashanti Nilayam Slip');
  const [scheduledSpeed, setScheduledSpeed] = useState(62);
  const [initialDelay, setInitialDelay] = useState(15);
  const [startingProgress, setStartingProgress] = useState(25);
  const [cutoffTime, setCutoffTime] = useState('15:30');
  const [minTransfer, setMinTransfer] = useState(25);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    void loadIndiaRailData()
      .then((d) => setDataset(d))
      .catch(() => {
        // Ignore if dataset unavailable
      });
  }, [isOpen]);

  const corridorTrains = useMemo(() => {
    if (!dataset || !origin || !destination) return [];
    return findTrainsForCorridor(dataset, origin, destination, 6);
  }, [dataset, origin, destination]);

  const resolvedPreview = useMemo(() => {
    if (!dataset || !origin || !destination) return null;
    return resolveJourneyStations(dataset, trainId, origin, destination);
  }, [dataset, trainId, origin, destination]);

  if (!isOpen) return null;

  const handleSelectMatchedTrain = (num: string, name: string, fromIdx: number, toIdx: number, stops: Array<[number, string, string, number]>) => {
    setTrainId(num);
    setTrainName(name);
    if (dataset) {
      const sCode = dataset.stations[stops[fromIdx][0]]?.c;
      const eCode = dataset.stations[stops[toIdx][0]]?.c;
      if (sCode) setOrigin(sCode);
      if (eCode) setDestination(eCode);
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);

    const cleanId = trainId.trim().toUpperCase();
    const cleanName = trainName.trim() || cleanId;
    const cleanFrom = origin.trim().toUpperCase();
    const cleanTo = destination.trim().toUpperCase();

    if (!cleanId || !cleanFrom || !cleanTo) {
      setError('Train number, Origin, and Destination are required.');
      return;
    }
    if (cleanFrom === cleanTo) {
      setError('Origin and Destination must be different.');
      return;
    }
    if (!resolvedPreview || resolvedPreview.stops.length < 2) {
      setError(
        'No valid corridor stops could be resolved for this Train Number and Origin/Destination. Pick one of the matching timetable trains or choose stations with a valid schedule.'
      );
      return;
    }

    const stopsPayload: FleetStopInput[] = resolvedPreview.stops.map((st, idx, arr) => ({
      station_code: st.station.c,
      station_name: st.station.n,
      lat: st.station.la,
      lng: st.station.ln,
      scheduled_arrival_hhmm: st.arr || null,
      scheduled_departure_hhmm: st.dep || null,
      day_offset: Math.max(0, (st.day || 1) - (arr[0].day || 1)),
      dwell_minutes: idx === 0 || idx === arr.length - 1 ? 0 : 2,
      is_fog_corridor: st.station.la >= 22.0,
    }));

    setIsSubmitting(true);
    try {
      await onAddTrain({
        train_id: cleanId,
        train_name: cleanName,
        origin_station: stopsPayload[0].station_code,
        destination_station: stopsPayload[stopsPayload.length - 1].station_code,
        scheduled_speed_kmh: scheduledSpeed,
        initial_delay_minutes: initialDelay,
        starting_progress_pct: startingProgress,
        connection_cutoff_hhmm: cutoffTime || null,
        min_transfer_minutes: minTransfer,
        stops: stopsPayload,
      });
      onClose();
    } catch (err) {
      if (err instanceof ApiClientError && (err.status === 409 || err.status === 422)) {
        setError(`Error ${err.status} (${err.code}): ${err.message}`);
      } else {
        setError(err instanceof Error ? err.message : 'Failed to add train to fleet.');
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  const stopCount = resolvedPreview?.stops.length ?? 0;

  return (
    <div
      className="fixed inset-0 z-[1000] bg-slate-900/50 backdrop-blur-xs flex items-center justify-center p-4 overflow-y-auto"
      role="dialog"
      aria-modal="true"
      aria-labelledby="add-train-modal-title"
    >
      <div className="bg-white rounded-2xl border border-slate-200 shadow-2xl w-full max-w-2xl overflow-hidden my-4">
        {/* Modal Header */}
        <div className="px-6 py-4 border-b border-slate-200 flex items-start justify-between gap-3">
          <div>
            <h2 id="add-train-modal-title" className="text-lg font-bold text-slate-900">
              Add Train to Live Simulation Fleet
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Search any of{' '}
              {dataset ? dataset.stations.length.toLocaleString() : '7,376'} Indian Railway
              stations &amp; 5,197 timetables or create a custom corridor.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close modal"
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-6 space-y-5">
          {error && (
            <div className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-800">
              {error}
            </div>
          )}

          {/* Section 1: Quick Import from India Timetable */}
          <div className="space-y-3">
            <h3 className="text-xs font-bold uppercase tracking-wide text-slate-700">
              Quick Import from India Timetable
            </h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <StationPicker
                id="modalOrigin"
                label="Origin Station"
                value={origin}
                placeholder="Search e.g. KCG, Hyderabad..."
                dataset={dataset}
                onChange={(code) => setOrigin(code)}
              />
              <StationPicker
                id="modalDest"
                label="Destination Station"
                value={destination}
                placeholder="Search e.g. VSG, Goa..."
                dataset={dataset}
                onChange={(code) => setDestination(code)}
              />
            </div>

            {corridorTrains.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-[11px] font-medium text-slate-500">Matching Trains</div>
                <div className="flex flex-wrap gap-1.5">
                  {corridorTrains.map(({ train, fromStopIdx, toStopIdx }) => {
                    const active = trainId.trim().toUpperCase() === train.num.toUpperCase();
                    const stopsCount = toStopIdx - fromStopIdx + 1;
                    return (
                      <button
                        key={train.num}
                        type="button"
                        onClick={() =>
                          handleSelectMatchedTrain(
                            train.num,
                            train.name,
                            fromStopIdx,
                            toStopIdx,
                            train.stops
                          )
                        }
                        className={`px-2.5 py-1 rounded-full text-[11px] font-semibold border transition-colors cursor-pointer ${
                          active
                            ? 'bg-slate-900 text-white border-slate-900'
                            : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                        }`}
                      >
                        {train.num} · {train.name} ({stopsCount} stops)
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>

          {/* Section 2: Train & Telemetry Setup */}
          <div className="space-y-3 pt-2 border-t border-slate-100">
            <h3 className="text-xs font-bold uppercase tracking-wide text-slate-700">
              Train &amp; Telemetry Setup
            </h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label
                  htmlFor="modalTrainNum"
                  className="block text-xs font-medium text-slate-700 mb-1"
                >
                  Train Number
                </label>
                <input
                  id="modalTrainNum"
                  type="text"
                  value={trainId}
                  onChange={(e) => setTrainId(e.target.value)}
                  className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300 focus:outline-none focus:ring-2 focus:ring-slate-900/15"
                />
              </div>
              <div>
                <label
                  htmlFor="modalTrainName"
                  className="block text-xs font-medium text-slate-700 mb-1"
                >
                  Train Name
                </label>
                <input
                  id="modalTrainName"
                  type="text"
                  value={trainName}
                  onChange={(e) => setTrainName(e.target.value)}
                  className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300 focus:outline-none focus:ring-2 focus:ring-slate-900/15"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div>
                <label
                  htmlFor="modalSpeed"
                  className="block text-xs font-medium text-slate-700 mb-1"
                >
                  Scheduled Speed (km/h)
                </label>
                <input
                  id="modalSpeed"
                  type="number"
                  min={20}
                  max={180}
                  value={scheduledSpeed}
                  onChange={(e) => setScheduledSpeed(Number(e.target.value))}
                  className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300 focus:outline-none"
                />
              </div>
              <div>
                <label
                  htmlFor="modalDelay"
                  className="block text-xs font-medium text-slate-700 mb-1"
                >
                  Initial Delay (min)
                </label>
                <input
                  id="modalDelay"
                  type="number"
                  min={0}
                  max={360}
                  value={initialDelay}
                  onChange={(e) => setInitialDelay(Number(e.target.value))}
                  className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300 focus:outline-none"
                />
              </div>
              <div>
                <div className="flex items-center justify-between text-xs mb-1">
                  <label htmlFor="modalProgress" className="font-medium text-slate-700">
                    Starting Progress
                  </label>
                  <span className="font-bold text-slate-900 tabular-nums">
                    {startingProgress}%
                  </span>
                </div>
                <input
                  id="modalProgress"
                  type="range"
                  min={0}
                  max={95}
                  step={5}
                  value={startingProgress}
                  onChange={(e) => setStartingProgress(Number(e.target.value))}
                  className="w-full accent-slate-900 mt-2 cursor-pointer"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label
                  htmlFor="modalCutoff"
                  className="block text-xs font-medium text-slate-700 mb-1"
                >
                  Optional Connection Cutoff Time
                </label>
                <input
                  id="modalCutoff"
                  type="time"
                  value={cutoffTime}
                  onChange={(e) => setCutoffTime(e.target.value)}
                  className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300 focus:outline-none"
                />
              </div>
              <div>
                <label
                  htmlFor="modalTransfer"
                  className="block text-xs font-medium text-slate-700 mb-1"
                >
                  Min Transfer (min)
                </label>
                <input
                  id="modalTransfer"
                  type="number"
                  min={5}
                  max={240}
                  value={minTransfer}
                  onChange={(e) => setMinTransfer(Number(e.target.value))}
                  className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300 focus:outline-none"
                />
              </div>
            </div>
          </div>

          {/* Preview Strip */}
          {stopCount >= 2 ? (
            <div className="rounded-xl border border-sky-200 bg-sky-50/70 px-3.5 py-2.5 flex items-center gap-2 text-xs text-sky-950">
              <CloudFog className="h-4 w-4 text-sky-700 shrink-0" />
              <span>
                <strong>{stopCount}</strong> real scheduled halts loaded · Auto-responds to Admin
                Weather &amp; Open-Meteo
              </span>
            </div>
          ) : (
            <div className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 flex items-center gap-2 text-xs text-amber-900">
              <CloudFog className="h-4 w-4 text-amber-700 shrink-0" />
              <span>
                No scheduled corridor stops resolved yet for {origin} → {destination}. Select a
                matching timetable train above to resolve stops before submitting.
              </span>
            </div>
          )}

          {/* Footer Buttons */}
          <div className="flex items-center justify-end gap-2.5 pt-1">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 rounded-xl border border-slate-300 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-700 cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isSubmitting || stopCount < 2}
              className="px-4 py-2 rounded-xl bg-slate-900 hover:bg-slate-800 disabled:opacity-60 disabled:cursor-not-allowed text-white text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer"
            >
              {isSubmitting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Train className="h-3.5 w-3.5" />
              )}
              + Add Train &amp; Start Moving on Map
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
