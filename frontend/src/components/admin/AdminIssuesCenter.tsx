import { useMemo, useState } from 'react';
import {
  AlertTriangle,
  CloudFog,
  Headphones,
  Loader2,
  MapPin,
  RefreshCw,
  RotateCcw,
  Search,
  Users,
} from 'lucide-react';
import type {
  CongestionHotspotItem,
  HelplineTicketAdminResponse,
  HelplineTicketStatus,
  NationalFleetTrainItem,
  WeatherZoneItem,
} from '../../types/api';
import { formatSignedMinutes } from '../../utils/timeFormat';

interface AdminIssuesCenterProps {
  tickets: HelplineTicketAdminResponse[];
  totalMatching: number;
  statusFilter: 'ALL' | HelplineTicketStatus;
  categoryFilter: string;
  onStatusFilterChange: (next: 'ALL' | HelplineTicketStatus) => void;
  onCategoryFilterChange: (next: string) => void;
  hasPrevPage: boolean;
  hasNextPage: boolean;
  pageNumber: number;
  onPrevPage: () => void;
  onNextPage: () => void;
  onRefreshQueue: () => void;
  queueError: string | null;
  updatingTicketId: string | null;
  onUpdateTicket: (
    ticketId: string,
    nextStatus: HelplineTicketStatus,
    operatorNote: string
  ) => void;
  checkinTrains: NationalFleetTrainItem[];
  fogZones: WeatherZoneItem[];
  hotspots: CongestionHotspotItem[];
  isSyncingWeather: boolean;
  onSyncWeather: () => void;
  onInspectTrain: (trainId: string) => void;
}

function formatRelativeAge(isoString: string): string {
  const ageMin = Math.max(0, Math.round((Date.now() - new Date(isoString).getTime()) / 60_000));
  if (ageMin < 60) return `${ageMin}m ago`;
  if (ageMin < 1440) return `${Math.floor(ageMin / 60)}h ago`;
  return `${Math.floor(ageMin / 1440)}d ago`;
}

export function AdminIssuesCenter({
  tickets,
  totalMatching,
  statusFilter,
  categoryFilter,
  onStatusFilterChange,
  onCategoryFilterChange,
  hasPrevPage,
  hasNextPage,
  pageNumber,
  onPrevPage,
  onNextPage,
  onRefreshQueue,
  queueError,
  updatingTicketId,
  onUpdateTicket,
  checkinTrains,
  fogZones,
  hotspots,
  isSyncingWeather,
  onSyncWeather,
  onInspectTrain,
}: AdminIssuesCenterProps) {
  const [activeSlotTab, setActiveSlotTab] = useState<'helpline' | 'checkins' | 'corridor'>(
    'helpline'
  );
  const [ticketQuery, setTicketQuery] = useState('');
  const [noteDrafts, setNoteDrafts] = useState<Record<string, string>>({});

  const visibleTickets = useMemo(() => {
    const q = ticketQuery.trim().toLowerCase();
    if (!q) return tickets;
    return tickets.filter(
      (tk) =>
        tk.ticket_id.toLowerCase().includes(q) ||
        (tk.train_id ?? '').toLowerCase().includes(q) ||
        (tk.station_code ?? '').toLowerCase().includes(q) ||
        tk.notes.toLowerCase().includes(q) ||
        (tk.operator_note ?? '').toLowerCase().includes(q)
    );
  }, [ticketQuery, tickets]);

  const openStatusCount = useMemo(
    () => tickets.filter((t) => t.status === 'OPEN').length,
    [tickets]
  );

  const acknowledgedCount = useMemo(
    () => tickets.filter((t) => t.status === 'ACKNOWLEDGED').length,
    [tickets]
  );

  const incidentCount = fogZones.length + hotspots.length;

  return (
    <section
      id="admin-issues-slot"
      aria-label="Admin Passenger Issues and Corridor Incidents Slot"
      className="bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden"
    >
      {/* Header */}
      <div className="px-5 py-4 border-b border-slate-200 flex flex-wrap items-center justify-between gap-3 bg-slate-50/70">
        <div className="flex items-center gap-2.5">
          <div className="h-9 w-9 rounded-xl bg-blue-700 text-white flex items-center justify-center shrink-0">
            <Headphones className="h-4 w-4" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-bold text-slate-900">
                Passenger Issues &amp; Corridor Incident Queue
              </h2>
              {openStatusCount > 0 && (
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-red-100 text-red-800">
                  {openStatusCount} Open
                </span>
              )}
              {acknowledgedCount > 0 && (
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-100 text-amber-900">
                  {acknowledgedCount} Acknowledged
                </span>
              )}
              {checkinTrains.length > 0 && (
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-100 text-indigo-800">
                  {checkinTrains.length} Crowdsourced Delay Reports
                </span>
              )}
            </div>
            <p className="text-[11px] text-slate-500">
              Triage zero-PII helpline tickets, inspect passenger-reported delay check-ins, and
              review active fog/headway incidents.
            </p>
          </div>
        </div>

        {/* Dedicated Slot Sub-Tabs */}
        <div
          role="tablist"
          aria-label="Admin issue categories"
          className="inline-flex flex-wrap gap-1 rounded-xl bg-slate-200/70 p-1 border border-slate-200"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeSlotTab === 'helpline'}
            onClick={() => setActiveSlotTab('helpline')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer ${
              activeSlotTab === 'helpline'
                ? 'bg-white text-blue-700 shadow-xs'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Helpline Tickets ({totalMatching}
            {hasNextPage ? '+' : ''})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeSlotTab === 'checkins'}
            onClick={() => setActiveSlotTab('checkins')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer ${
              activeSlotTab === 'checkins'
                ? 'bg-white text-indigo-800 shadow-xs'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Delay Check-ins ({checkinTrains.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeSlotTab === 'corridor'}
            onClick={() => setActiveSlotTab('corridor')}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer ${
              activeSlotTab === 'corridor'
                ? 'bg-white text-amber-800 shadow-xs'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Fog &amp; Hotspots ({incidentCount})
          </button>
        </div>
      </div>

      {/* Tab 1: Passenger Helpline Tickets */}
      {activeSlotTab === 'helpline' && (
        <div className="p-5 space-y-4">
          {/* Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Filter helpline tickets by status"
                value={statusFilter}
                onChange={(e) =>
                  onStatusFilterChange(e.target.value as 'ALL' | HelplineTicketStatus)
                }
                className="px-2.5 py-1.5 text-xs rounded-xl border border-slate-200 bg-white text-slate-700"
              >
                <option value="ALL">All Statuses</option>
                <option value="OPEN">OPEN</option>
                <option value="ACKNOWLEDGED">ACKNOWLEDGED</option>
                <option value="RESOLVED">RESOLVED</option>
              </select>

              <select
                aria-label="Filter helpline tickets by category"
                value={categoryFilter}
                onChange={(e) => onCategoryFilterChange(e.target.value)}
                className="px-2.5 py-1.5 text-xs rounded-xl border border-slate-200 bg-white text-slate-700"
              >
                <option value="ALL">All Categories</option>
                <option value="MISSED_CONNECTION_TDR">Missed Connection / TDR</option>
                <option value="FOG_DELAY_ASSISTANCE">Fog Delay Assistance</option>
                <option value="GENERAL_SUPPORT">General Support</option>
              </select>

              <div className="relative">
                <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={ticketQuery}
                  onChange={(e) => setTicketQuery(e.target.value)}
                  placeholder="Filter by train, station, note..."
                  aria-label="Filter helpline tickets by train or note"
                  className="pl-8 pr-2.5 py-1.5 text-xs rounded-xl border border-slate-200 bg-slate-50 focus:bg-white w-52"
                />
              </div>
            </div>

            <button
              type="button"
              onClick={onRefreshQueue}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-700 cursor-pointer"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh Queue
            </button>
          </div>

          {queueError && (
            <div
              role="alert"
              className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-900"
            >
              {queueError}
            </div>
          )}

          {visibleTickets.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-6 text-center text-xs text-slate-500">
              No passenger helpline issue tickets match the active filter.
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
              {visibleTickets.map((tk) => {
                const draftNote = noteDrafts[tk.ticket_id] ?? tk.operator_note ?? '';
                const isBusy = updatingTicketId === tk.ticket_id;
                const ageLabel = formatRelativeAge(tk.created_at);

                const handleAction = (nextStatus: HelplineTicketStatus, fallbackNote: string) => {
                  onUpdateTicket(tk.ticket_id, nextStatus, draftNote.trim() || fallbackNote);
                };

                return (
                  <div
                    key={tk.ticket_id}
                    className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-2.5 text-xs flex flex-col justify-between"
                  >
                    <div className="space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-bold text-slate-900">{tk.ticket_id}</span>
                          {tk.train_id ? (
                            <button
                              type="button"
                              onClick={() => onInspectTrain(tk.train_id!)}
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg bg-blue-50 hover:bg-blue-100 text-blue-800 border border-blue-200 text-[11px] font-semibold cursor-pointer"
                            >
                              <MapPin className="h-3 w-3" />
                              Train {tk.train_id}
                            </button>
                          ) : (
                            <span className="text-[11px] font-medium text-slate-500">General</span>
                          )}
                        </div>
                        <div className="flex items-center gap-1.5">
                          <span className="text-[11px] text-slate-500">{ageLabel}</span>
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                              tk.status === 'RESOLVED'
                                ? 'bg-emerald-100 text-emerald-800'
                                : tk.status === 'ACKNOWLEDGED'
                                  ? 'bg-amber-100 text-amber-900'
                                  : 'bg-red-100 text-red-800'
                            }`}
                          >
                            {tk.status}
                          </span>
                        </div>
                      </div>

                      <div className="text-[11px] text-slate-600">
                        {tk.category.replace(/_/g, ' ')}
                        {tk.station_code ? ` · Station ${tk.station_code}` : ''} ·{' '}
                        {tk.dispatch_mode}
                      </div>

                      {tk.notes && (
                        <div className="rounded-lg bg-white border border-slate-200 px-2.5 py-2 text-[11px] text-slate-700 italic">
                          {tk.notes}
                        </div>
                      )}

                      {tk.operator_note && (
                        <div className="rounded-lg bg-amber-50 border border-amber-200 px-2.5 py-1.5 text-[11px] text-amber-950">
                          <strong>Operator Note:</strong> {tk.operator_note}
                        </div>
                      )}
                    </div>

                    <div className="space-y-2 pt-1 border-t border-slate-200/70">
                      <input
                        type="text"
                        value={draftNote}
                        maxLength={400}
                        onChange={(e) =>
                          setNoteDrafts((prev) => ({
                            ...prev,
                            [tk.ticket_id]: e.target.value,
                          }))
                        }
                        placeholder="Operator guidance note (visible to ticket holder)..."
                        className="w-full px-2.5 py-1.5 text-[11px] rounded-lg border border-slate-200 bg-white"
                      />

                      <div className="flex flex-wrap items-center gap-1.5">
                        {tk.status === 'OPEN' && (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() =>
                              handleAction(
                                'ACKNOWLEDGED',
                                'Operator reviewing delay & 139/14646 guidance.'
                              )
                            }
                            className="px-2.5 py-1 rounded-lg bg-amber-500 hover:bg-amber-600 disabled:opacity-50 text-white text-[11px] font-bold cursor-pointer"
                          >
                            Acknowledge
                          </button>
                        )}
                        {tk.status !== 'RESOLVED' ? (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() =>
                              handleAction(
                                'RESOLVED',
                                'Assisted via official 139/14646 guidance and IRCTC TDR rules.'
                              )
                            }
                            className="px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white text-[11px] font-bold cursor-pointer"
                          >
                            Mark Resolved
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() =>
                              handleAction('OPEN', draftNote.trim() || 'Reopened for follow-up.')
                            }
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-50 text-slate-700 text-[11px] font-semibold cursor-pointer"
                          >
                            <RotateCcw className="h-3 w-3" />
                            Reopen
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {(hasPrevPage || hasNextPage) && (
            <div className="flex items-center justify-between pt-2 border-t border-slate-100 text-xs">
              <button
                type="button"
                disabled={!hasPrevPage}
                onClick={onPrevPage}
                className="px-3 py-1 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-40 font-semibold cursor-pointer"
              >
                Prev
              </button>
              <span className="text-slate-500">
                Page {pageNumber} · {totalMatching}
                {hasNextPage ? '+' : ''} matching
              </span>
              <button
                type="button"
                disabled={!hasNextPage}
                onClick={onNextPage}
                className="px-3 py-1 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-40 font-semibold cursor-pointer"
              >
                Next
              </button>
            </div>
          )}
        </div>
      )}

      {/* Tab 2: Crowdsourced Passenger Delay Check-ins */}
      {activeSlotTab === 'checkins' && (
        <div className="p-5 space-y-3">
          <div className="rounded-xl border border-indigo-200 bg-indigo-50/70 px-3.5 py-2.5 text-xs text-indigo-950 flex items-center gap-2">
            <Users className="h-4 w-4 text-indigo-700 shrink-0" />
            <span>
              <strong>CROWDSOURCED (UNVERIFIED):</strong> Recent passenger-submitted station check-ins
              from the last 90 minutes (single uncorroborated report capped at +120 min; median used
              across multiple reports). Click any train to inspect its map position and fog
              corridor.
            </span>
          </div>

          {checkinTrains.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-6 text-center text-xs text-slate-500">
              No active passenger delay check-ins reported in the last 90 minutes.
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
              {checkinTrains.map((tr) => (
                <div
                  key={tr.train_id}
                  className="rounded-xl border border-indigo-200 bg-white p-3.5 space-y-2 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-slate-900">
                      {tr.train_id} · {tr.train_name}
                    </span>
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-100 text-indigo-800">
                      CROWDSOURCED
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-600">{tr.route_label}</div>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] pt-1">
                    <span className="font-semibold text-slate-800">
                      Station: {tr.checkin_station_code || tr.current_station_code} ·{' '}
                      {formatSignedMinutes(tr.delay_minutes_p50)}
                    </span>
                    <button
                      type="button"
                      onClick={() => onInspectTrain(tr.train_id)}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-[11px] font-semibold cursor-pointer"
                    >
                      <MapPin className="h-3 w-3" />
                      Inspect on Map
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Tab 3: Fog & Congestion Corridor Incidents */}
      {activeSlotTab === 'corridor' && (
        <div className="p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs text-slate-600">
              Active low-visibility fog corridors and bunched railway sections across India.
            </p>
            <button
              type="button"
              disabled={isSyncingWeather}
              onClick={onSyncWeather}
              className="px-3 py-1.5 rounded-xl bg-blue-700 hover:bg-blue-800 text-white text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-60"
            >
              {isSyncingWeather ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" />
              )}
              Sync Open-Meteo Weather
            </button>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="space-y-2">
              <div className="text-xs font-bold text-slate-900 flex items-center gap-1.5">
                <CloudFog className="h-3.5 w-3.5 text-amber-600" />
                Active Fog Zones ({fogZones.length})
              </div>
              {fogZones.length === 0 ? (
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-500">
                  All 25 corridor weather nodes report clear visibility.
                </div>
              ) : (
                <div className="space-y-1.5 max-h-64 overflow-y-auto pr-1">
                  {fogZones.map((z) => {
                    const isDense = z.preset_id === 'severe_fog' || z.visibility_km <= 0.9;
                    return (
                      <div
                        key={z.zone_id}
                        className={`flex items-center justify-between gap-2 text-xs rounded-xl border px-3 py-2 ${
                          isDense
                            ? 'border-red-200 bg-red-50/70'
                            : 'border-amber-200 bg-amber-50/70'
                        }`}
                      >
                        <div>
                          <span className="font-bold text-slate-900">{z.zone_name}</span>{' '}
                          <span className="text-slate-500">({z.zone_id})</span>
                          <div className="text-[10px] text-slate-500">{z.region} India</div>
                        </div>
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-bold tabular-nums ${
                            isDense ? 'bg-red-100 text-red-800' : 'bg-amber-100 text-amber-900'
                          }`}
                        >
                          {z.visibility_km.toFixed(1)} km · {Math.round(z.temperature_c)}°C
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="space-y-2">
              <div className="text-xs font-bold text-slate-900 flex items-center gap-1.5">
                <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
                Tight-Headway Hotspots ({hotspots.length})
              </div>
              {hotspots.length === 0 ? (
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-500">
                  No tight-headway hotspots detected right now.
                </div>
              ) : (
                <div className="space-y-1.5 max-h-64 overflow-y-auto pr-1">
                  {hotspots.slice(0, 15).map((hs) => (
                    <div
                      key={hs.section_key}
                      className="flex items-center justify-between gap-2 text-xs rounded-xl border border-slate-200 bg-slate-50/70 px-3 py-2"
                    >
                      <div>
                        <div className="font-bold text-slate-900">{hs.section_key}</div>
                        <div className="text-[10px] text-slate-500 tabular-nums">
                          {hs.overlapping_trains} overlapping trains · +{hs.cascade_delay_minutes}m
                          cascade
                        </div>
                      </div>
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                          hs.severity === 'SEVERE'
                            ? 'bg-red-100 text-red-800'
                            : 'bg-amber-100 text-amber-900'
                        }`}
                      >
                        {hs.min_headway_minutes}m gap
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
