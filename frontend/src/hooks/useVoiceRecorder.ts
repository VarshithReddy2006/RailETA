import { useCallback, useEffect, useRef, useState } from 'react';

const MAX_SECONDS = 15;
const MAX_AUDIO_BYTES = 1_048_576;
// Order matters: Chrome/Firefox support webm or ogg, Safari only mp4.
const MIME_CANDIDATES = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'];

function pickMimeType(): string | undefined {
  if (typeof MediaRecorder === 'undefined') return undefined;
  return MIME_CANDIDATES.find((t) => MediaRecorder.isTypeSupported(t));
}

export function isRecordingSupported(): boolean {
  return (
    typeof navigator !== 'undefined' &&
    !!navigator.mediaDevices?.getUserMedia &&
    typeof MediaRecorder !== 'undefined'
  );
}

interface UseVoiceRecorderOptions {
  onRecorded: (audio: Blob) => void;
}

export function useVoiceRecorder({ onRecorded }: UseVoiceRecorderOptions) {
  const [isRecording, setIsRecording] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(MAX_SECONDS);
  const [error, setError] = useState<string | null>(null);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<number | null>(null);
  const onRecordedRef = useRef(onRecorded);
  onRecordedRef.current = onRecorded;

  const releaseMic = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
  }, []);

  const stop = useCallback(() => {
    const recorder = recorderRef.current;
    if (recorder && recorder.state !== 'inactive') recorder.stop();
  }, []);

  const start = useCallback(async () => {
    setError(null);
    if (!isRecordingSupported()) {
      setError('Voice recording is not supported in this browser.');
      return;
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      const denied = err instanceof DOMException && err.name === 'NotAllowedError';
      setError(
        denied
          ? 'Microphone access was blocked. Allow it in your browser settings and try again.'
          : 'No microphone was found.'
      );
      return;
    }

    const mimeType = pickMimeType();
    const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
    streamRef.current = stream;
    recorderRef.current = recorder;
    chunksRef.current = [];

    recorder.ondataavailable = (e) => {
      if (e.data.size > 0) chunksRef.current.push(e.data);
    };
    recorder.onerror = () => {
      releaseMic();
      setIsRecording(false);
      chunksRef.current = [];
      setError('Recording failed. Please try again.');
    };
    recorder.onstop = () => {
      releaseMic();
      setIsRecording(false);
      const type = recorder.mimeType || mimeType || 'audio/webm';
      const blob = new Blob(chunksRef.current, { type });
      chunksRef.current = [];
      if (blob.size === 0) {
        setError('No audio was captured. Please try speaking again.');
        return;
      }
      if (blob.size > MAX_AUDIO_BYTES) {
        setError('Recording exceeded 1 MB. Please ask a shorter question.');
        return;
      }
      onRecordedRef.current(blob);
    };

    recorder.start();
    setIsRecording(true);
    let remaining = MAX_SECONDS;
    setSecondsLeft(remaining);
    timerRef.current = window.setInterval(() => {
      remaining -= 1;
      setSecondsLeft(Math.max(0, remaining));
      if (remaining <= 0) {
        stop();
      }
    }, 1000);
  }, [releaseMic, stop]);

  // Release the microphone if the page unmounts mid-recording.
  useEffect(
    () => () => {
      const recorder = recorderRef.current;
      if (recorder) {
        recorder.onstop = null;
        if (recorder.state !== 'inactive') recorder.stop();
      }
      releaseMic();
    },
    [releaseMic]
  );

  return { isRecording, secondsLeft, error, start, stop };
}
