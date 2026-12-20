import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { AlertCircle, ArrowLeft, Loader2, Mic, Send, Square, Volume2 } from 'lucide-react';
import { ApiClientError, apiClient } from '../api/client';
import { isRecordingSupported, useVoiceRecorder } from '../hooks/useVoiceRecorder';
import type { VoiceIntent, VoiceQueryResponse } from '../types/api';

interface VoicePageProps {
  journeyId: string | null;
  onBackToTrip?: () => void;
  onClearStaleJourney?: () => void;
}

const LANGUAGES: { code: string; label: string }[] = [
  { code: 'unknown', label: 'Auto-detect' },
  { code: 'hi-IN', label: 'हिन्दी (Hindi)' },
  { code: 'en-IN', label: 'English' },
  { code: 'te-IN', label: 'తెలుగు (Telugu)' },
  { code: 'ta-IN', label: 'தமிழ் (Tamil)' },
  { code: 'ml-IN', label: 'മലയാളം (Malayalam)' },
  { code: 'mr-IN', label: 'मराठी (Marathi)' },
  { code: 'kn-IN', label: 'ಕನ್ನಡ (Kannada)' },
  { code: 'bn-IN', label: 'বাংলা (Bengali)' },
  { code: 'gu-IN', label: 'ગુજરાતી (Gujarati)' },
  { code: 'pa-IN', label: 'ਪੰਜਾਬੀ (Punjabi)' },
  { code: 'od-IN', label: 'ଓଡ଼ିଆ (Odia)' },
];

const EXAMPLES = [
  'Where is train 12302?',
  'ट्रेन 12302 कितनी लेट है?',
  'Will I miss my connection?',
  'Where can I catch up with my train?',
  'నా కనెక్షన్ అందుతుందా?',
  'வேறு ரயில் இருக்கிறதா?',
];

const INTENT_LABELS: Record<VoiceIntent, string> = {
  train_status: 'Train status',
  train_delay: 'Train delay',
  connection_risk: 'Connection risk',
  alternatives: 'Alternatives',
  catch_up: 'Catch up',
  unknown: 'Not understood',
};

const WARNING_TEXT: Record<string, string> = {
  NO_VOICE_FOR_LANGUAGE: 'Spoken replies are not available in this language yet. Showing text only.',
  TTS_UNAVAILABLE: 'The voice reply could not be generated. Showing text only.',
  MOCK_MODE: 'Demo mode: this is a sample answer, not your recording.',
  TEXT_FALLBACK_NO_SPEECH_KEY: 'Text assistant mode (speech service not configured for audio playback).',
  STALE_JOURNEY_CLEARED: 'Previous trip session expired, so I answered without trip context.',
};

type Phase = 'idle' | 'listening' | 'thinking' | 'speaking';

interface Turn {
  id: number;
  response?: VoiceQueryResponse;
  error?: string;
}

const FRIENDLY_ERROR: Record<string, string> = {
  EMPTY_AUDIO: 'No speech was captured. Hold and speak clearly for at least 1 second.',
  VOICE_AUDIO_REJECTED: 'Could not process that audio clip. Keep it under 15 seconds and speak clearly.',
  VOICE_UNAVAILABLE: 'Live speech recognition is unavailable here—use the text box below to ask.',
  UNSUPPORTED_AUDIO_TYPE: 'Your browser recorded an unsupported audio format. Try typing your question below.',
};

function toFriendlyVoiceError(err: unknown): string {
  if (err instanceof ApiClientError && FRIENDLY_ERROR[err.code]) {
    return FRIENDLY_ERROR[err.code];
  }
  return err instanceof Error ? err.message : 'Something went wrong. Please try again.';
}

function playAudio(response: VoiceQueryResponse, ref: { current: HTMLAudioElement | null }): Promise<void> {
  if (!response.audio_base64) return Promise.resolve();
  ref.current?.pause();
  const audio = new Audio(`data:${response.audio_mime_type ?? 'audio/wav'};base64,${response.audio_base64}`);
  ref.current = audio;
  return new Promise((resolve) => {
    audio.onended = () => resolve();
    audio.onerror = () => resolve();
    // Autoplay can be blocked after a network wait (notably iOS Safari); the replay button covers that.
    audio.play().catch(() => resolve());
  });
}

export function VoicePage({ journeyId, onBackToTrip, onClearStaleJourney }: VoicePageProps) {
  const [language, setLanguage] = useState('unknown');
  const [phase, setPhase] = useState<Phase>('idle');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [awaiting, setAwaiting] = useState<'missed_station' | null>(null);
  const [textInput, setTextInput] = useState('');
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const mountedRef = useRef(true);
  const nextId = useRef(1);
  const phaseRef = useRef(phase);
  phaseRef.current = phase;
  const languageRef = useRef(language);
  languageRef.current = language;
  const journeyRef = useRef(journeyId);
  journeyRef.current = journeyId;
  const awaitingRef = useRef<'missed_station' | null>(awaiting);
  awaitingRef.current = awaiting;
  const onClearStaleRef = useRef(onClearStaleJourney);
  onClearStaleRef.current = onClearStaleJourney;

  const runVoiceCall = useCallback(
    async (
      exec: (jId: string | null) => Promise<VoiceQueryResponse>
    ): Promise<VoiceQueryResponse> => {
      try {
        return await exec(journeyRef.current);
      } catch (err) {
        if (err instanceof ApiClientError && err.status === 404 && journeyRef.current) {
          journeyRef.current = null;
          onClearStaleRef.current?.();
          const retryResp = await exec(null);
          return {
            ...retryResp,
            warnings: [...retryResp.warnings, 'STALE_JOURNEY_CLEARED'],
          };
        }
        throw err;
      }
    },
    []
  );

  const handleRecorded = useCallback(async (blob: Blob) => {
    const id = nextId.current++;
    setPhase('thinking');
    try {
      const response = await runVoiceCall((jId) =>
        apiClient.voiceQuery(blob, {
          language: languageRef.current,
          journeyId: jId,
          pendingIntent: awaitingRef.current === 'missed_station' ? 'catch_up' : null,
        })
      );
      if (!mountedRef.current) return;
      setAwaiting(response.awaiting ?? null);
      setTurns((t) => [...t, { id, response }]);
      setPhase('speaking');
      await playAudio(response, audioRef);
    } catch (err) {
      if (!mountedRef.current) return;
      setAwaiting(null);
      setTurns((t) => [...t, { id, error: toFriendlyVoiceError(err) }]);
    } finally {
      if (mountedRef.current) setPhase('idle');
    }
  }, [runVoiceCall]);

  const { isRecording, secondsLeft, error: recorderError, start, stop } = useVoiceRecorder({
    onRecorded: handleRecorded,
  });

  useEffect(() => {
    if (isRecording) {
      setPhase('listening');
    } else {
      setPhase((prev) => (prev === 'listening' ? 'idle' : prev));
    }
  }, [isRecording]);

  useEffect(() => {
    setAwaiting(null);
  }, [journeyId]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      audioRef.current?.pause();
    };
  }, []);

  const supported = isRecordingSupported();
  const isThinking = phase === 'thinking';
  const isSpeaking = phase === 'speaking';

  const stopSpeaking = () => {
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current.currentTime = 0;
    }
    setPhase('idle');
  };

  const onMicClick = () => {
    if (isRecording) {
      stop();
    } else if (isSpeaking) {
      stopSpeaking();
      void start();
    } else if (!isThinking) {
      audioRef.current?.pause();
      void start();
    }
  };

  const handleTextSubmit = useCallback(
    async (queryText: string) => {
      const clean = queryText.trim();
      if (!clean || phaseRef.current === 'thinking') return;
      audioRef.current?.pause();
      const id = nextId.current++;
      setPhase('thinking');
      setTextInput('');
      try {
        const response = await runVoiceCall((jId) =>
          apiClient.voiceTextQuery(clean, {
            language: languageRef.current,
            journeyId: jId,
            pendingIntent: awaitingRef.current === 'missed_station' ? 'catch_up' : null,
          })
        );
        if (!mountedRef.current) return;
        setAwaiting(response.awaiting ?? null);
        setTurns((t) => [...t, { id, response }]);
        if (response.audio_base64) {
          setPhase('speaking');
          await playAudio(response, audioRef);
        }
      } catch (err) {
        if (!mountedRef.current) return;
        setAwaiting(null);
        setTurns((t) => [...t, { id, error: toFriendlyVoiceError(err) }]);
      } finally {
        if (mountedRef.current) setPhase('idle');
      }
    },
    [runVoiceCall]
  );

  const handleFormSubmit = (e: FormEvent) => {
    e.preventDefault();
    void handleTextSubmit(textInput);
  };

  const status =
    phase === 'listening'
      ? `Listening… tap to stop (${secondsLeft}s)`
      : isThinking
        ? 'Thinking…'
        : isSpeaking
          ? 'Speaking… tap mic to interrupt'
          : 'Tap the mic and ask about your train';

  return (
    <div className="max-w-2xl mx-auto px-4 sm:px-6 py-8 space-y-6">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Voice Assistant</h1>
          <p className="text-sm text-slate-600 mt-1">
            Ask in your own language. For example: where is my train, will I miss my connection, or
            what other train can I take.
          </p>
        </div>
        {onBackToTrip && (
          <button
            type="button"
            onClick={onBackToTrip}
            className="shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 cursor-pointer"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to my trip
          </button>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-3 text-xs">
        <label className="flex items-center gap-2 text-slate-700 font-medium">
          Language
          <select
            value={language}
            onChange={(e) => setLanguage(e.target.value)}
            disabled={phase !== 'idle'}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs focus:outline-none focus:ring-2 focus:ring-slate-900/15"
          >
            {LANGUAGES.map((l) => (
              <option key={l.code} value={l.code}>
                {l.label}
              </option>
            ))}
          </select>
        </label>
        <span className="px-2.5 py-1 rounded-full border border-slate-200 bg-white text-slate-600">
          {journeyId
            ? `Using your trip ${journeyId}`
            : 'No trip loaded: connection and alternatives need a planned trip'}
        </span>
        {awaiting === 'missed_station' && (
          <span className="px-2.5 py-1 rounded-full border border-amber-200 bg-amber-50 text-amber-800 font-medium">
            Waiting for: station you missed
          </span>
        )}
      </div>

      <div className="flex flex-col items-center gap-3 py-6 rounded-2xl border border-slate-200 bg-white">
        <button
          type="button"
          onClick={onMicClick}
          disabled={!supported || isThinking}
          aria-label={isRecording ? 'Stop recording' : isSpeaking ? 'Interrupt and record' : 'Start recording'}
          className={`h-24 w-24 rounded-full flex items-center justify-center text-white shadow-md transition-colors focus:outline-none focus:ring-4 focus:ring-slate-900/20 ${
            isRecording
              ? 'bg-red-600 hover:bg-red-700 animate-pulse cursor-pointer'
              : isThinking
                ? 'bg-slate-400 cursor-not-allowed'
                : 'bg-slate-900 hover:bg-slate-800 cursor-pointer'
          } disabled:cursor-not-allowed`}
        >
          {isRecording ? (
            <Square className="h-9 w-9" />
          ) : phase === 'thinking' ? (
            <Loader2 className="h-9 w-9 animate-spin" />
          ) : phase === 'speaking' ? (
            <Volume2 className="h-9 w-9" />
          ) : (
            <Mic className="h-9 w-9" />
          )}
        </button>
        <p className="text-sm font-medium text-slate-700" role="status" aria-live="polite">
          {supported ? status : 'Voice recording is not supported in this browser.'}
        </p>
        {isSpeaking && (
          <button
            type="button"
            onClick={stopSpeaking}
            className="text-xs font-semibold px-3 py-1 rounded-full border border-slate-200 bg-slate-50 hover:bg-slate-100 text-slate-700 cursor-pointer"
          >
            Stop speaking
          </button>
        )}
        {recorderError && (
          <p className="flex items-center gap-1.5 text-xs text-red-700">
            <AlertCircle className="h-3.5 w-3.5" />
            {recorderError}
          </p>
        )}
      </div>

      <form onSubmit={handleFormSubmit} className="flex items-center gap-2">
        <input
          type="text"
          value={textInput}
          onChange={(e) => setTextInput(e.target.value)}
          disabled={isThinking || isRecording}
          placeholder={
            awaiting === 'missed_station'
              ? 'Type the station you missed (e.g. Kazipet)...'
              : 'Or type a question (e.g. Where is train 12302?)...'
          }
          aria-label="Type a question for the train assistant"
          className="flex-1 rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-slate-900/15"
        />
        <button
          type="submit"
          disabled={isThinking || isRecording || !textInput.trim()}
          className="px-4 py-2.5 rounded-xl bg-slate-900 hover:bg-slate-800 disabled:opacity-50 text-white text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer disabled:cursor-not-allowed"
        >
          <Send className="h-3.5 w-3.5" />
          Ask
        </button>
      </form>

      {turns.length === 0 && (
        <div className="text-xs text-slate-500 space-y-1.5">
          <p className="font-semibold text-slate-600">Try asking (click any)</p>
          <div className="flex flex-wrap gap-2">
            {EXAMPLES.map((ex) => (
              <button
                key={ex}
                type="button"
                disabled={isThinking || isRecording}
                onClick={() => void handleTextSubmit(ex)}
                className="px-2.5 py-1 rounded-full bg-slate-100 hover:bg-slate-200 border border-slate-200 text-slate-700 transition-colors cursor-pointer disabled:opacity-50"
              >
                “{ex}”
              </button>
            ))}
          </div>
        </div>
      )}

      <ul className="space-y-4">
        {turns.map((turn) => (
          <li key={turn.id} className="space-y-2">
            {turn.error ? (
              <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 flex items-start gap-2">
                <AlertCircle className="h-4 w-4 mt-0.5 shrink-0" />
                {turn.error}
              </div>
            ) : turn.response ? (
              <>
                <div className="ml-auto max-w-[85%] rounded-2xl rounded-br-sm bg-slate-900 text-white px-4 py-2.5 text-sm">
                  {turn.response.transcript || '(nothing heard)'}
                </div>
                <div className="max-w-[85%] rounded-2xl rounded-bl-sm border border-slate-200 bg-white px-4 py-3 space-y-2">
                  <p className="text-sm text-slate-900">{turn.response.answer_text}</p>
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-semibold">
                    <span className="px-2 py-0.5 rounded-full bg-slate-100 text-slate-700 border border-slate-200">
                      {INTENT_LABELS[turn.response.intent]}
                    </span>
                    {turn.response.train_id && (
                      <span className="px-2 py-0.5 rounded-full bg-slate-100 text-slate-700 border border-slate-200">
                        Train {turn.response.train_id}
                      </span>
                    )}
                    {turn.response.data_source === 'SIMULATED' && (
                      <span className="px-2 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200">
                        Simulated data
                      </span>
                    )}
                    {turn.response.audio_base64 && (
                      <button
                        type="button"
                        onClick={() => void playAudio(turn.response!, audioRef)}
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-white text-slate-700 border border-slate-200 hover:bg-slate-50 cursor-pointer"
                      >
                        <Volume2 className="h-3 w-3" />
                        Replay
                      </button>
                    )}
                  </div>
                  {turn.response.warnings.map((w) => (
                    <p key={w} className="text-xs text-slate-500">
                      {WARNING_TEXT[w] ?? w}
                    </p>
                  ))}
                </div>
              </>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
