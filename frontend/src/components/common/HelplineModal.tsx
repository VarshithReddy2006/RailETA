import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import QRCode from 'qrcode';
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  ClipboardList,
  Copy,
  ExternalLink,
  Headphones,
  Loader2,
  Mail,
  MessageSquare,
  PhoneCall,
  QrCode,
  RefreshCw,
  ShieldAlert,
  Trash2,
  Volume2,
  X,
} from 'lucide-react';
import { ApiClientError, apiClient } from '../../api/client';
import {
  buildPnrSmsCommand,
  buildStaticHelplineDirectory,
} from '../../mocks/helplineShared';
import type {
  HelplineCategory,
  HelplineDirectoryResponse,
  HelplineTicketPublicResponse,
  RiskBand,
} from '../../types/api';

interface HelplineModalProps {
  isOpen: boolean;
  onClose: () => void;
  trainId?: string;
  stationCode?: string;
  journeyId?: string;
  riskBand?: RiskBand;
}

interface StoredTicketRef {
  ticket_id: string;
  access_token: string;
  train_id?: string | null;
  category: HelplineCategory;
  created_at: string;
}

const MY_TICKETS_STORAGE_KEY = 'raileta_my_helpline_tickets';

function loadStoredTicketRefs(): StoredTicketRef[] {
  try {
    const raw = window.localStorage.getItem(MY_TICKETS_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is StoredTicketRef =>
        Boolean(item && typeof item.ticket_id === 'string' && typeof item.access_token === 'string')
    );
  } catch {
    return [];
  }
}

function saveStoredTicketRefs(refs: StoredTicketRef[]): void {
  try {
    window.localStorage.setItem(MY_TICKETS_STORAGE_KEY, JSON.stringify(refs.slice(0, 25)));
  } catch {
    // Ignore storage quota errors
  }
}

function defaultCategoryForRisk(riskBand?: RiskBand): HelplineCategory {
  if (riskBand === 'HIGH_RISK' || riskBand === 'AT_RISK' || riskBand === 'DEPARTED') {
    return 'MISSED_CONNECTION_TDR';
  }
  return 'FOG_DELAY_ASSISTANCE';
}

export function HelplineModal({
  isOpen,
  onClose,
  trainId,
  stationCode,
  journeyId,
  riskBand,
}: HelplineModalProps) {
  const modalRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  const [tab, setTab] = useState<'official' | 'ticket' | 'my_tickets'>('official');
  const [directory, setDirectory] = useState<HelplineDirectoryResponse>(() =>
    buildStaticHelplineDirectory({ trainId, stationCode, riskBand })
  );
  const [pnrInput, setPnrInput] = useState('');
  const [debouncedPnrDigits, setDebouncedPnrDigits] = useState('');
  const [qrUri, setQrUri] = useState('tel:139');
  const [qrLabel, setQrLabel] = useState('Dial 139 Indian Railways (Scan from Phone)');
  const [qrDataUrl, setQrDataUrl] = useState<string>('');
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [syncNote, setSyncNote] = useState<string | null>(null);

  // Anonymous issue ticket form state (Option B: zero PII)
  const [category, setCategory] = useState<HelplineCategory>(() => defaultCategoryForRisk(riskBand));
  const [notes, setNotes] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [ticketError, setTicketError] = useState<string | null>(null);
  const [lastCreatedTicket, setLastCreatedTicket] = useState<HelplineTicketPublicResponse | null>(
    null
  );

  // Passenger localStorage tracking state
  const [savedRefs, setSavedRefs] = useState<StoredTicketRef[]>(() =>
    typeof window !== 'undefined' ? loadStoredTicketRefs() : []
  );
  const [trackedTickets, setTrackedTickets] = useState<
    Record<string, { data?: HelplineTicketPublicResponse; error?: string }>
  >({});
  const [isRefreshingTickets, setIsRefreshingTickets] = useState(false);

  // Sync default ticket category whenever modal opens or riskBand changes (#11)
  useEffect(() => {
    if (!isOpen) return;
    setCategory(defaultCategoryForRisk(riskBand));
    setTicketError(null);
  }, [isOpen, riskBand]);

  // Escape-to-close + Tab focus trap + focus restoration (#18)
  useEffect(() => {
    if (!isOpen) return;
    previousFocusRef.current = document.activeElement as HTMLElement | null;

    const getFocusable = () => {
      if (!modalRef.current) return [] as HTMLElement[];
      return Array.from(
        modalRef.current.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        )
      ).filter((el) => el.offsetParent !== null || el === modalRef.current);
    };

    const focusTimer = window.setTimeout(() => {
      const first = getFocusable()[0] ?? modalRef.current;
      first?.focus();
    }, 0);

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key === 'Tab') {
        const focusables = getFocusable();
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey) {
          if (document.activeElement === first || !modalRef.current?.contains(document.activeElement)) {
            e.preventDefault();
            last.focus();
          }
        } else if (
          document.activeElement === last ||
          !modalRef.current?.contains(document.activeElement)
        ) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    document.addEventListener('keydown', onKeyDown);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener('keydown', onKeyDown);
      previousFocusRef.current?.focus?.();
    };
  }, [isOpen, onClose]);

  // Immediate static fallback update + 400ms debounced backend directory sync (no PNR sent!) (#4, #14)
  useEffect(() => {
    if (!isOpen) return;
    const fallback = buildStaticHelplineDirectory({ trainId, stationCode, riskBand });
    setDirectory(fallback);
    if (fallback.recommended_channel_id === '14646_irctc') {
      setQrUri('tel:14646');
      setQrLabel('Dial 14646 IRCTC TDR (Scan from Phone)');
    } else {
      setQrUri('tel:139');
      setQrLabel('Dial 139 Indian Railways (Scan from Phone)');
    }

    let cancelled = false;
    setSyncNote(null);
    const timer = window.setTimeout(() => {
      void apiClient
        .getHelplineDirectory({
          trainId,
          stationCode,
          riskBand,
        })
        .then((res) => {
          if (cancelled) return;
          setDirectory(res);
          setSyncNote(null);
          if (res.recommended_channel_id === '14646_irctc') {
            setQrUri('tel:14646');
            setQrLabel('Dial 14646 IRCTC TDR (Scan from Phone)');
          } else {
            setQrUri('tel:139');
            setQrLabel('Dial 139 Indian Railways (Scan from Phone)');
          }
        })
        .catch(() => {
          if (!cancelled) {
            setSyncNote('Using bundled offline official helpline directory (server unreachable).');
          }
        });
    }, 400);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [isOpen, trainId, stationCode, riskBand]);

  // Debounce PNR input (400ms) and only activate when empty or 10 digits, purely client-side (#4)
  useEffect(() => {
    const clean = pnrInput.replace(/\D/g, '').slice(0, 10);
    const timer = window.setTimeout(() => {
      if (clean.length === 0 || clean.length === 10) {
        setDebouncedPnrDigits(clean);
      } else {
        setDebouncedPnrDigits('');
      }
    }, 400);
    return () => window.clearTimeout(timer);
  }, [pnrInput]);

  useEffect(() => {
    if (!isOpen || !qrUri) return;
    let cancelled = false;
    void QRCode.toDataURL(qrUri, { width: 136, margin: 1 })
      .then((url) => {
        if (!cancelled) setQrDataUrl(url);
      })
      .catch(() => {
        if (!cancelled) setQrDataUrl('');
      });
    return () => {
      cancelled = true;
    };
  }, [isOpen, qrUri]);

  const refreshSavedTickets = useCallback(async () => {
    const refs = loadStoredTicketRefs();
    setSavedRefs(refs);
    if (refs.length === 0) return;
    setIsRefreshingTickets(true);
    try {
      const results = await Promise.all(
        refs.map(async (ref) => {
          try {
            const data = await apiClient.getHelplineRequest(ref.ticket_id, ref.access_token);
            return { ticketId: ref.ticket_id, entry: { data }, notFound: false };
          } catch (err) {
            const isNotFound =
              (err instanceof ApiClientError && err.status === 404) ||
              (err instanceof Error && /not found/i.test(err.message));
            return {
              ticketId: ref.ticket_id,
              entry: {
                error: err instanceof Error ? err.message : 'Unable to refresh ticket.',
              },
              notFound: isNotFound,
            };
          }
        })
      );
      const missingIds = new Set(results.filter((r) => r.notFound).map((r) => r.ticketId));
      if (missingIds.size > 0) {
        const survivingRefs = refs.filter((r) => !missingIds.has(r.ticket_id));
        saveStoredTicketRefs(survivingRefs);
        setSavedRefs(survivingRefs);
      }
      setTrackedTickets(
        Object.fromEntries(
          results.filter((r) => !r.notFound).map((r) => [r.ticketId, r.entry])
        )
      );
    } finally {
      setIsRefreshingTickets(false);
    }
  }, []);

  // Poll My Tickets every 30s while modal is open (#13)
  useEffect(() => {
    if (!isOpen || savedRefs.length === 0) return;
    void refreshSavedTickets();
    const id = window.setInterval(() => {
      if (!document.hidden) {
        void refreshSavedTickets();
      }
    }, 30_000);
    return () => window.clearInterval(id);
  }, [isOpen, savedRefs.length, refreshSavedTickets]);

  if (!isOpen) return null;

  const pnrDigitsCount = pnrInput.replace(/\D/g, '').length;
  const pnrSmsCommand = buildPnrSmsCommand(debouncedPnrDigits);
  const allSmsCommands = [...directory.sms_commands, pnrSmsCommand];

  const copyText = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      window.setTimeout(() => setCopiedId((cur) => (cur === id ? null : cur)), 2000);
    } catch {
      // Clipboard blocked
    }
  };

  const speakGuide = () => {
    if (typeof window === 'undefined' || !('speechSynthesis' in window)) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(directory.spoken_script);
    utter.lang = 'en-IN';
    utter.rate = 0.95;
    window.speechSynthesis.speak(utter);
  };

  const handleSubmitTicket = async (e: FormEvent) => {
    e.preventDefault();
    if (category === 'EMERGENCY_139_ESCALATION') return;
    setTicketError(null);
    setIsSubmitting(true);
    try {
      const created = await apiClient.createHelplineRequest({
        category,
        train_id: trainId || null,
        journey_id: journeyId || null,
        station_code: stationCode || null,
        notes: notes.trim(),
      });
      const { access_token, ...publicTicket } = created;
      const newRef: StoredTicketRef = {
        ticket_id: created.ticket_id,
        access_token,
        train_id: created.train_id,
        category: created.category,
        created_at: created.created_at,
      };
      const updatedRefs = [newRef, ...loadStoredTicketRefs().filter((r) => r.ticket_id !== created.ticket_id)];
      saveStoredTicketRefs(updatedRefs);
      setSavedRefs(updatedRefs);
      setTrackedTickets((prev) => ({
        ...prev,
        [created.ticket_id]: { data: publicTicket },
      }));
      setLastCreatedTicket(publicTicket);
    } catch (err) {
      setTicketError(err instanceof Error ? err.message : 'Failed to create helpline ticket.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const removeLocalTicket = (ticketId: string) => {
    const next = loadStoredTicketRefs().filter((r) => r.ticket_id !== ticketId);
    saveStoredTicketRefs(next);
    setSavedRefs(next);
  };

  const isEmergencyCategory = category === 'EMERGENCY_139_ESCALATION';
  const displayedCreatedTicket = lastCreatedTicket
    ? (trackedTickets[lastCreatedTicket.ticket_id]?.data ?? lastCreatedTicket)
    : null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Indian Railways Helpline 139 and IRCTC Support"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs"
    >
      <div
        ref={modalRef}
        tabIndex={-1}
        className="bg-white rounded-2xl border border-slate-200 shadow-2xl w-full max-w-3xl max-h-[90vh] flex flex-col overflow-hidden outline-none"
      >
        {/* Header */}
        <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between gap-3 bg-slate-900 text-white">
          <div className="flex items-center gap-2.5">
            <div className="h-9 w-9 rounded-xl bg-emerald-500/20 text-emerald-300 flex items-center justify-center">
              <Headphones className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-sm font-bold">
                Railway Helpline 139 &amp; IRCTC TDR Support
              </h2>
              <p className="text-[11px] text-slate-300">
                Official 139 / 14646 / 112 Dial, Offline SMS, Desktop QR Bridge &amp; Zero-PII Issue Queue (standard telecom rates may apply)
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close helpline modal"
            className="p-1.5 rounded-lg text-slate-300 hover:text-white hover:bg-slate-800 cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Mode Tabs */}
        <div className="px-5 pt-3 border-b border-slate-200 bg-slate-50 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => setTab('official')}
            className={`px-3.5 py-2 text-xs font-bold rounded-t-xl border-b-2 transition-colors cursor-pointer ${
              tab === 'official'
                ? 'border-slate-900 text-slate-900 bg-white'
                : 'border-transparent text-slate-500 hover:text-slate-800'
            }`}
          >
            Official 139 / 14646 / Offline SMS
          </button>
          <button
            type="button"
            onClick={() => setTab('ticket')}
            className={`px-3.5 py-2 text-xs font-bold rounded-t-xl border-b-2 transition-colors cursor-pointer ${
              tab === 'ticket'
                ? 'border-slate-900 text-slate-900 bg-white'
                : 'border-transparent text-slate-500 hover:text-slate-800'
            }`}
          >
            Log Issue / Operator Guidance
          </button>
          <button
            type="button"
            onClick={() => {
              setTab('my_tickets');
              void refreshSavedTickets();
            }}
            className={`px-3.5 py-2 text-xs font-bold rounded-t-xl border-b-2 transition-colors cursor-pointer inline-flex items-center gap-1.5 ${
              tab === 'my_tickets'
                ? 'border-slate-900 text-slate-900 bg-white'
                : 'border-transparent text-slate-500 hover:text-slate-800'
            }`}
          >
            <ClipboardList className="h-3.5 w-3.5" />
            My Tickets ({savedRefs.length})
          </button>
        </div>

        {/* Scrollable Body */}
        <div className="p-5 overflow-y-auto space-y-5">
          {syncNote && (
            <div className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2 text-[11px] text-amber-900 flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              {syncNote}
            </div>
          )}

          {tab === 'official' && (
            <>
              {/* Recommended Guidance Banner */}
              <div className="rounded-xl border border-amber-200 bg-amber-50/80 p-3.5 flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs text-amber-950">
                  <div className="font-bold">
                    {directory.has_journey_context
                      ? 'Recommended for Your Current Journey'
                      : 'Official Railways & IRCTC Quick Access'}
                  </div>
                  <p className="mt-0.5 text-amber-900">{directory.recommended_reason}</p>
                </div>
                {typeof window !== 'undefined' && 'speechSynthesis' in window && (
                  <button
                    type="button"
                    onClick={speakGuide}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white border border-amber-300 text-xs font-semibold text-amber-950 hover:bg-amber-100 cursor-pointer shrink-0"
                  >
                    <Volume2 className="h-3.5 w-3.5" />
                    Read Guide Aloud
                  </button>
                )}
              </div>

              {/* Official Dial Cards + Desktop QR Scanner */}
              <div className="grid grid-cols-1 md:grid-cols-12 gap-4 items-start">
                <div className="md:col-span-8 space-y-2.5">
                  {directory.channels.map((ch) => {
                    const isRec = ch.id === directory.recommended_channel_id;
                    return (
                      <div
                        key={ch.id}
                        className={`rounded-xl border p-3.5 space-y-2 ${
                          isRec
                            ? 'border-slate-900 bg-slate-50/70 ring-1 ring-slate-900/10'
                            : 'border-slate-200 bg-white'
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div>
                            <div className="flex items-center gap-2">
                              <span className="text-xs font-bold text-slate-900">{ch.name}</span>
                              {isRec && (
                                <span className="text-[10px] font-extrabold px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800">
                                  RECOMMENDED
                                </span>
                              )}
                            </div>
                            <div className="text-[11px] text-slate-500">{ch.availability}</div>
                          </div>
                          <div className="flex items-center gap-1.5">
                            <a
                              href={ch.dial_uri}
                              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold"
                            >
                              <PhoneCall className="h-3.5 w-3.5" />
                              Call {ch.number}
                            </a>
                            <button
                              type="button"
                              onClick={() => {
                                setQrUri(ch.dial_uri);
                                setQrLabel(`Dial ${ch.number} (${ch.name})`);
                              }}
                              title="Show QR code for phone"
                              className="p-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-100 text-slate-700 cursor-pointer"
                            >
                              <QrCode className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>
                        <p className="text-[11px] text-slate-600">{ch.description}</p>
                        <div className="flex flex-wrap gap-1.5">
                          {ch.ivr_steps.map((step) => (
                            <span
                              key={step}
                              className="text-[10px] font-semibold px-2 py-0.5 rounded bg-slate-100 text-slate-700 border border-slate-200"
                            >
                              {step}
                            </span>
                          ))}
                        </div>
                        <div className="text-[10px] text-slate-400 flex flex-wrap items-center justify-between gap-2">
                          <span>Verified: {ch.last_verified}</span>
                          <a
                            href={ch.source_url}
                            target="_blank"
                            rel="noreferrer"
                            className="underline hover:text-slate-600 inline-flex items-center gap-1"
                          >
                            Official source <ExternalLink className="h-2.5 w-2.5" />
                          </a>
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* Desktop Phone Bridge QR Code */}
                <div className="md:col-span-4 rounded-xl border border-slate-200 bg-slate-50 p-4 flex flex-col items-center text-center space-y-2.5">
                  <div className="text-xs font-bold text-slate-900">On a Laptop? Scan to Dial</div>
                  {qrDataUrl ? (
                    <img
                      src={qrDataUrl}
                      alt={qrLabel}
                      className="h-34 w-34 rounded-lg border border-slate-200 bg-white p-1"
                    />
                  ) : (
                    <div className="h-34 w-34 rounded-lg bg-slate-200 animate-pulse" />
                  )}
                  <div className="text-[11px] font-semibold text-slate-700">{qrLabel}</div>
                  <p className="text-[10px] text-slate-500">
                    Point your phone camera here to open the dialer or pre-filled SMS immediately.
                  </p>
                </div>
              </div>

              {/* Offline 139 SMS Builder */}
              <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-xs font-bold text-slate-900 flex items-center gap-1.5">
                      <MessageSquare className="h-3.5 w-3.5 text-slate-700" />
                      Offline 139 SMS Commands (Works Without Mobile Internet)
                    </div>
                    <p className="text-[11px] text-slate-500">
                      {trainId
                        ? `Pre-filled for train ${trainId.toUpperCase()}${
                            directory.resolved_std_code
                              ? ` (STD ${directory.resolved_std_code} for ${stationCode?.toUpperCase()})`
                              : stationCode
                                ? ` near ${stationCode.toUpperCase()} — replace <STD-CODE> with telecom STD code`
                                : ''
                          }.`
                        : 'Plan a journey to pre-fill train & station STD code, or enter a 10-digit PNR locally below:'}
                    </p>
                  </div>
                  <div className="flex flex-col items-end">
                    <input
                      type="text"
                      inputMode="numeric"
                      value={pnrInput}
                      maxLength={10}
                      onChange={(e) => setPnrInput(e.target.value.replace(/\D/g, '').slice(0, 10))}
                      placeholder="10-digit PNR (local only)"
                      aria-label="10-digit PNR for client-side SMS generation"
                      className="px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 bg-white w-48"
                    />
                    {pnrDigitsCount > 0 && pnrDigitsCount < 10 && (
                      <span className="text-[10px] text-amber-700 mt-0.5">
                        Enter all 10 digits ({pnrDigitsCount}/10)
                      </span>
                    )}
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                  {allSmsCommands.map((cmd) => (
                    <div
                      key={cmd.id}
                      className="rounded-xl border border-slate-200 bg-white p-3 flex flex-col justify-between gap-2"
                    >
                      <div>
                        <div className="text-[11px] font-bold text-slate-900">{cmd.label}</div>
                        <code className="block mt-1 px-2 py-1 rounded bg-slate-100 text-[11px] font-mono font-bold text-slate-900 break-all">
                          {cmd.command_text}
                        </code>
                        <p className="text-[10px] text-slate-500 mt-1">{cmd.description}</p>
                      </div>
                      <div className="flex items-center gap-1.5 pt-1">
                        <a
                          href={cmd.sms_uri}
                          className="flex-1 text-center py-1.5 px-2 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-[11px] font-semibold"
                        >
                          Send SMS
                        </a>
                        <button
                          type="button"
                          onClick={() => void copyText(cmd.id, cmd.command_text)}
                          className="p-1.5 rounded-lg border border-slate-200 hover:bg-slate-100 text-slate-700 cursor-pointer"
                          title="Copy SMS text"
                        >
                          {copiedId === cmd.id ? (
                            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                          ) : (
                            <Copy className="h-3.5 w-3.5" />
                          )}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setQrUri(cmd.sms_uri);
                            setQrLabel(`SMS to 139: "${cmd.command_text}"`);
                          }}
                          className="p-1.5 rounded-lg border border-slate-200 hover:bg-slate-100 text-slate-700 cursor-pointer"
                          title="Show QR for SMS"
                        >
                          <QrCode className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {/* Official Portals, Refund Rules PDF & TDR Email */}
              <div className="flex flex-wrap items-center justify-between gap-2.5 pt-1 border-t border-slate-200">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void copyText('summary', directory.prefilled_complaint_summary)}
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-800 cursor-pointer"
                  >
                    {copiedId === 'summary' ? (
                      <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                    {copiedId === 'summary' ? 'Copied Journey Summary!' : 'Copy Journey Details'}
                  </button>
                  {directory.mailto_tdr_uri && (
                    <a
                      href={directory.mailto_tdr_uri}
                      title="IRCTC responds only to emails sent from your registered email ID"
                      className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-800"
                    >
                      <Mail className="h-3.5 w-3.5" />
                      Email IRCTC TDR Desk (registered email ID only)
                    </a>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <a
                    href={directory.refund_rules_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-300 bg-white hover:bg-slate-50 text-slate-800 text-xs font-semibold"
                  >
                    IRCTC TDR &amp; Refund Rules (PDF)
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                  <a
                    href={directory.railmadad_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold"
                  >
                    Open RailMadad
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                  <a
                    href={directory.irctc_equery_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-300 bg-white hover:bg-slate-50 text-slate-800 text-xs font-semibold"
                  >
                    IRCTC eQuery
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                </div>
              </div>
            </>
          )}

          {tab === 'ticket' && (
            <div className="space-y-4">
              {displayedCreatedTicket ? (
                <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                      <span className="text-sm font-bold text-emerald-950">
                        Anonymous Issue Ticket Logged: {displayedCreatedTicket.ticket_id}
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-white border border-emerald-300 text-emerald-900">
                        Status: {displayedCreatedTicket.status}
                      </span>
                      <button
                        type="button"
                        onClick={() => setTab('my_tickets')}
                        className="px-2.5 py-1 rounded-lg bg-slate-900 text-white text-[11px] font-semibold cursor-pointer"
                      >
                        Track in My Tickets
                      </button>
                    </div>
                  </div>
                  <p className="text-xs text-emerald-900">
                    Saved securely to this browser&apos;s <strong>My Tickets</strong> tab using a
                    private access token (no phone number or email stored on RailETA servers).
                  </p>
                  <div className="rounded-lg bg-white border border-emerald-200 p-3 text-xs text-slate-800">
                    <strong>Immediate Next Step:</strong> {displayedCreatedTicket.recommended_action}
                  </div>
                  {displayedCreatedTicket.operator_note && (
                    <div className="rounded-lg bg-amber-50 border border-amber-200 p-3 text-xs text-amber-950">
                      <strong>Operator Update:</strong> {displayedCreatedTicket.operator_note}
                    </div>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      setLastCreatedTicket(null);
                      setNotes('');
                    }}
                    className="text-xs font-semibold text-slate-700 underline cursor-pointer"
                  >
                    Log another anonymous issue
                  </button>
                </div>
              ) : (
                <form onSubmit={(e) => void handleSubmitTicket(e)} className="space-y-3.5">
                  <p className="text-xs text-slate-600">
                    Log a zero-PII issue report into RailETA&apos;s Operator Guidance Queue (stored
                    anonymously with a private ticket token in this browser — no phone number or
                    email collected). Check updates anytime in <strong>My Tickets</strong> or dial
                    official <strong>139 / 14646</strong> directly.
                  </p>

                  {ticketError && (
                    <div
                      role="alert"
                      className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900"
                    >
                      {ticketError}
                    </div>
                  )}

                  <div>
                    <label
                      htmlFor="helpline-category"
                      className="block text-xs font-semibold text-slate-700 mb-1"
                    >
                      Issue Category
                    </label>
                    <select
                      id="helpline-category"
                      value={category}
                      onChange={(e) => setCategory(e.target.value as HelplineCategory)}
                      className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300 bg-white"
                    >
                      <option value="MISSED_CONNECTION_TDR">Missed Connection / IRCTC TDR Guidance</option>
                      <option value="FOG_DELAY_ASSISTANCE">Winter Fog Delay / Platform Enquiry</option>
                      <option value="GENERAL_SUPPORT">General Passenger Support</option>
                      <option value="EMERGENCY_139_ESCALATION">
                        Urgent Medical / Security Emergency (Dial 139 / 112)
                      </option>
                    </select>
                  </div>

                  {isEmergencyCategory ? (
                    <div
                      role="alert"
                      className="rounded-xl border-2 border-red-300 bg-red-50 p-4 space-y-3"
                    >
                      <div className="flex items-start gap-2.5 text-red-900">
                        <ShieldAlert className="h-5 w-5 shrink-0 text-red-600 mt-0.5" />
                        <div>
                          <div className="text-xs font-extrabold uppercase tracking-wide">
                            Do Not Wait for a Web Queue in an Emergency
                          </div>
                          <p className="text-xs mt-1">
                            Web tickets cannot dispatch medical or security response. Dial{' '}
                            <strong>139 (Press 1)</strong> for Railway Protection Force / onboard
                            medical aid, or <strong>112</strong> for national emergency services.
                          </p>
                        </div>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        <a
                          href="tel:139"
                          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-red-600 hover:bg-red-700 text-white text-xs font-bold"
                        >
                          <PhoneCall className="h-3.5 w-3.5" />
                          Call 139 (Press 1)
                        </a>
                        <a
                          href="tel:112"
                          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-slate-900 hover:bg-slate-800 text-white text-xs font-bold"
                        >
                          <AlertTriangle className="h-3.5 w-3.5" />
                          Call 112 Emergency
                        </a>
                      </div>
                    </div>
                  ) : (
                    <>
                      <div>
                        <label
                          htmlFor="helpline-notes"
                          className="block text-xs font-semibold text-slate-700 mb-1"
                        >
                          Brief Non-PII Note (Station, Connection Train, or Question)
                        </label>
                        <textarea
                          id="helpline-notes"
                          rows={3}
                          maxLength={400}
                          value={notes}
                          onChange={(e) => setNotes(e.target.value)}
                          placeholder="Example: Delay near Kanpur Central in dense fog; checking alternate connection options..."
                          className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300"
                        />
                        <p className="text-[10px] text-slate-500 mt-1">
                          Do not include phone numbers, emails, or 10-digit PNRs — any detected PII
                          is redacted automatically before storage.
                        </p>
                      </div>

                      <button
                        type="submit"
                        disabled={isSubmitting}
                        className="w-full py-2.5 px-4 rounded-xl bg-slate-900 hover:bg-slate-800 disabled:opacity-60 text-white text-xs font-semibold flex items-center justify-center gap-2 cursor-pointer"
                      >
                        {isSubmitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                        Log Anonymous Issue Ticket
                      </button>
                    </>
                  )}
                </form>
              )}
            </div>
          )}

          {tab === 'my_tickets' && (
            <div className="space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div className="text-xs text-slate-600">
                  Tickets logged in this browser are protected by per-ticket tokens and auto-refresh
                  every 30s while this window is open.
                </div>
                <button
                  type="button"
                  onClick={() => void refreshSavedTickets()}
                  disabled={isRefreshingTickets || savedRefs.length === 0}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-50 text-xs font-semibold text-slate-700 cursor-pointer shrink-0"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${isRefreshingTickets ? 'animate-spin' : ''}`} />
                  Refresh Now
                </button>
              </div>

              {savedRefs.length === 0 ? (
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-6 text-center space-y-2">
                  <p className="text-xs text-slate-600">
                    No helpline issue tickets saved on this device yet.
                  </p>
                  <button
                    type="button"
                    onClick={() => setTab('ticket')}
                    className="px-3.5 py-1.5 rounded-lg bg-slate-900 text-white text-xs font-semibold cursor-pointer"
                  >
                    Log an Issue Ticket
                  </button>
                </div>
              ) : (
                <div className="space-y-2.5">
                  {savedRefs.map((ref) => {
                    const entry = trackedTickets[ref.ticket_id];
                    const tk = entry?.data;
                    return (
                      <div
                        key={ref.ticket_id}
                        className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-2 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="font-bold text-slate-900">
                            {ref.ticket_id} · {(tk?.train_id ?? ref.train_id) || 'General'}
                          </div>
                          <div className="flex items-center gap-2">
                            <span
                              className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                                tk?.status === 'RESOLVED'
                                  ? 'bg-emerald-100 text-emerald-800'
                                  : tk?.status === 'ACKNOWLEDGED'
                                    ? 'bg-amber-100 text-amber-900'
                                    : 'bg-slate-200 text-slate-800'
                              }`}
                            >
                              {tk?.status ?? (entry?.error ? 'UNAVAILABLE' : 'CHECKING...')}
                            </span>
                            <button
                              type="button"
                              onClick={() => removeLocalTicket(ref.ticket_id)}
                              title="Remove from local device history"
                              className="p-1 rounded text-slate-400 hover:text-red-600 cursor-pointer"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>

                        <div className="text-[11px] text-slate-600">
                          {(tk?.category ?? ref.category).replace(/_/g, ' ')} · Created{' '}
                          {new Date(tk?.created_at ?? ref.created_at).toLocaleString('en-IN')}
                        </div>

                        {entry?.error && (
                          <div className="text-[11px] text-red-700">{entry.error}</div>
                        )}

                        {tk?.notes && (
                          <div className="text-[11px] text-slate-700 bg-white rounded-lg border border-slate-200 px-2.5 py-1.5">
                            {tk.notes}
                          </div>
                        )}

                        {tk?.operator_note && (
                          <div className="text-[11px] text-amber-950 bg-amber-50 rounded-lg border border-amber-200 px-2.5 py-1.5">
                            <strong>Operator Note:</strong> {tk.operator_note}
                          </div>
                        )}

                        {tk?.recommended_action && (
                          <div className="text-[11px] text-slate-600">
                            <strong>Guidance:</strong> {tk.recommended_action}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
