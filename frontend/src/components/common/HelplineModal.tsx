import { useEffect, useState, type FormEvent } from 'react';
import QRCode from 'qrcode';
import {
  AlertCircle,
  CheckCircle2,
  Copy,
  ExternalLink,
  Headphones,
  Loader2,
  Mail,
  MessageSquare,
  PhoneCall,
  QrCode,
  RefreshCw,
  Volume2,
  X,
} from 'lucide-react';
import { apiClient } from '../../api/client';
import type {
  HelplineCategory,
  HelplineContactMethod,
  HelplineDirectoryResponse,
  HelplineTicketResponse,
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

export function HelplineModal({
  isOpen,
  onClose,
  trainId,
  stationCode,
  journeyId,
  riskBand,
}: HelplineModalProps) {
  const [tab, setTab] = useState<'official' | 'ticket'>('official');
  const [directory, setDirectory] = useState<HelplineDirectoryResponse | null>(null);
  const [pnrInput, setPnrInput] = useState('');
  const [qrUri, setQrUri] = useState('tel:139');
  const [qrLabel, setQrLabel] = useState('Dial 139 (Scan from Phone)');
  const [qrDataUrl, setQrDataUrl] = useState<string>('');
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  // Support ticket form state
  const [category, setCategory] = useState<HelplineCategory>(
    riskBand === 'HIGH_RISK' || riskBand === 'AT_RISK'
      ? 'MISSED_CONNECTION_TDR'
      : 'FOG_DELAY_ASSISTANCE'
  );
  const [contactMethod, setContactMethod] = useState<HelplineContactMethod>('PHONE');
  const [contactValue, setContactValue] = useState('');
  const [notes, setNotes] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [ticketError, setTicketError] = useState<string | null>(null);
  const [activeTicket, setActiveTicket] = useState<HelplineTicketResponse | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    setLoadError(null);
    void apiClient
      .getHelplineDirectory({
        trainId,
        stationCode,
        riskBand,
        pnr: pnrInput.trim() || undefined,
      })
      .then((res) => {
        if (!cancelled) {
          setDirectory(res);
          if (res.recommended_channel_id === '14646_irctc') {
            setQrUri('tel:14646');
            setQrLabel('Dial 14646 IRCTC TDR (Scan from Phone)');
          } else {
            setQrUri('tel:139');
            setQrLabel('Dial 139 Indian Railways (Scan from Phone)');
          }
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setLoadError(err instanceof Error ? err.message : 'Unable to load helpline directory.');
        }
      });
    return () => {
      cancelled = true;
    };
  }, [isOpen, trainId, stationCode, riskBand, pnrInput]);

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

  if (!isOpen) return null;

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
    if (!directory || typeof window === 'undefined' || !('speechSynthesis' in window)) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(directory.spoken_script);
    utter.lang = 'en-IN';
    utter.rate = 0.95;
    window.speechSynthesis.speak(utter);
  };

  const handleSubmitTicket = async (e: FormEvent) => {
    e.preventDefault();
    setTicketError(null);
    setIsSubmitting(true);
    try {
      const created = await apiClient.createHelplineRequest({
        category,
        contact_method: contactMethod,
        contact_value: contactValue.trim(),
        train_id: trainId || null,
        journey_id: journeyId || null,
        station_code: stationCode || null,
        notes: notes.trim(),
      });
      setActiveTicket(created);
    } catch (err) {
      setTicketError(err instanceof Error ? err.message : 'Failed to create helpline ticket.');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleRefreshTicket = async () => {
    if (!activeTicket) return;
    try {
      const updated = await apiClient.getHelplineRequest(activeTicket.ticket_id);
      setActiveTicket(updated);
    } catch {
      // keep existing state
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Indian Railways Helpline 139 & IRCTC Support"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs"
    >
      <div className="bg-white rounded-2xl border border-slate-200 shadow-2xl w-full max-w-3xl max-h-[90vh] flex flex-col overflow-hidden">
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
                100% Free Official Call, Offline 139 SMS, Desktop QR Bridge &amp; AWS Support Queue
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
        <div className="px-5 pt-3 border-b border-slate-200 bg-slate-50 flex gap-2">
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
            Request RailETA Support Ticket
          </button>
        </div>

        {/* Scrollable Body */}
        <div className="p-5 overflow-y-auto space-y-5">
          {loadError && (
            <div
              role="alert"
              className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-900 flex items-center gap-2"
            >
              <AlertCircle className="h-4 w-4 shrink-0" />
              {loadError}
            </div>
          )}

          {tab === 'official' && directory && (
            <>
              {/* Recommended Guidance Banner */}
              <div className="rounded-xl border border-amber-200 bg-amber-50/80 p-3.5 flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs text-amber-950">
                  <div className="font-bold">Recommended for Your Current Status</div>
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
                          isRec ? 'border-slate-900 bg-slate-50/70 ring-1 ring-slate-900/10' : 'border-slate-200 bg-white'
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
                      Pre-filled for train {trainId || '12302'}. Optionally enter 10-digit PNR:
                    </p>
                  </div>
                  <input
                    type="text"
                    value={pnrInput}
                    maxLength={10}
                    onChange={(e) => setPnrInput(e.target.value.replace(/\D/g, ''))}
                    placeholder="Optional 10-digit PNR"
                    className="px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 bg-white w-44"
                  />
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                  {directory.sms_commands.map((cmd) => (
                    <div
                      key={cmd.id}
                      className="rounded-xl border border-slate-200 bg-white p-3 flex flex-col justify-between gap-2"
                    >
                      <div>
                        <div className="text-[11px] font-bold text-slate-900">{cmd.label}</div>
                        <code className="block mt-1 px-2 py-1 rounded bg-slate-100 text-[11px] font-mono font-bold text-slate-900">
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

              {/* Official Portals & 1-Click TDR Email */}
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
                      className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-800"
                    >
                      <Mail className="h-3.5 w-3.5" />
                      Email IRCTC TDR Desk
                    </a>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2">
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
              {activeTicket ? (
                <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                      <span className="text-sm font-bold text-emerald-950">
                        Ticket {activeTicket.ticket_id}
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-white border border-emerald-300 text-emerald-900">
                        Status: {activeTicket.status}
                      </span>
                      <button
                        type="button"
                        onClick={() => void handleRefreshTicket()}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-white border border-slate-200 text-[11px] font-semibold text-slate-700 hover:bg-slate-50 cursor-pointer"
                      >
                        <RefreshCw className="h-3 w-3" />
                        Refresh
                      </button>
                    </div>
                  </div>
                  <p className="text-xs text-emerald-900">
                    Contact saved safely as <strong>{activeTicket.contact_masked}</strong> (Dispatch:{' '}
                    {activeTicket.dispatch_mode}).
                  </p>
                  <div className="rounded-lg bg-white border border-emerald-200 p-3 text-xs text-slate-800">
                    <strong>Immediate Next Step:</strong> {activeTicket.recommended_action}
                  </div>
                  {activeTicket.operator_note && (
                    <div className="rounded-lg bg-amber-50 border border-amber-200 p-3 text-xs text-amber-950">
                      <strong>Operator Update:</strong> {activeTicket.operator_note}
                    </div>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      setActiveTicket(null);
                      setNotes('');
                    }}
                    className="text-xs font-semibold text-slate-700 underline cursor-pointer"
                  >
                    Submit another request
                  </button>
                </div>
              ) : (
                <form onSubmit={(e) => void handleSubmitTicket(e)} className="space-y-3.5">
                  <p className="text-xs text-slate-600">
                    Log a support request into RailETA&apos;s DynamoDB &amp; AWS SNS Helpdesk Queue so
                    operators can assist alongside official 139/14646 channels.
                  </p>

                  {ticketError && (
                    <div
                      role="alert"
                      className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900"
                    >
                      {ticketError}
                    </div>
                  )}

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs font-semibold text-slate-700 mb-1">
                        Issue Category
                      </label>
                      <select
                        value={category}
                        onChange={(e) => setCategory(e.target.value as HelplineCategory)}
                        className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300 bg-white"
                      >
                        <option value="MISSED_CONNECTION_TDR">Missed Connection / IRCTC TDR Help</option>
                        <option value="FOG_DELAY_ASSISTANCE">Winter Fog Delay / Platform Enquiry</option>
                        <option value="EMERGENCY_139_ESCALATION">Urgent Medical / Security Escalation</option>
                        <option value="GENERAL_SUPPORT">General Passenger Support</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-slate-700 mb-1">
                        Contact Channel
                      </label>
                      <select
                        value={contactMethod}
                        onChange={(e) => setContactMethod(e.target.value as HelplineContactMethod)}
                        className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300 bg-white"
                      >
                        <option value="PHONE">Phone Number (+91 Indian Mobile)</option>
                        <option value="EMAIL">Email Address</option>
                      </select>
                    </div>
                  </div>

                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">
                      {contactMethod === 'PHONE' ? 'Indian Mobile Number' : 'Email Address'}
                    </label>
                    <input
                      type={contactMethod === 'PHONE' ? 'tel' : 'email'}
                      required
                      value={contactValue}
                      onChange={(e) => setContactValue(e.target.value)}
                      placeholder={
                        contactMethod === 'PHONE' ? '+919876543210' : 'passenger@example.com'
                      }
                      className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300"
                    />
                  </div>

                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-1">
                      Brief Note (Station, Coach, or Connection Question)
                    </label>
                    <textarea
                      rows={2}
                      value={notes}
                      onChange={(e) => setNotes(e.target.value)}
                      placeholder="Example: Crossing CNB in dense fog, need TDR timing confirmation..."
                      className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300"
                    />
                  </div>

                  <button
                    type="submit"
                    disabled={isSubmitting}
                    className="w-full py-2.5 px-4 rounded-xl bg-slate-900 hover:bg-slate-800 disabled:opacity-60 text-white text-xs font-semibold flex items-center justify-center gap-2 cursor-pointer"
                  >
                    {isSubmitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                    Submit Helpline Support Ticket
                  </button>
                </form>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
