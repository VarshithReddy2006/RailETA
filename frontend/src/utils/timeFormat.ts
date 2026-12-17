export function getLocalTimezoneShort(): string {
  try {
    const parts = new Intl.DateTimeFormat(undefined, { timeZoneName: 'short' }).formatToParts(
      new Date()
    );
    return parts.find((p) => p.type === 'timeZoneName')?.value ?? 'Local';
  } catch {
    return 'Local';
  }
}

export function formatLocalTime(isoString: string | null | undefined, includeTz = false): string {
  if (!isoString) return 'N/A';
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return 'Invalid time';

  const formatted = new Intl.DateTimeFormat(undefined, {
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date);

  return includeTz ? `${formatted} ${getLocalTimezoneShort()}` : formatted;
}

export function formatLocalDateTime(isoString: string | null | undefined): string {
  if (!isoString) return 'N/A';
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return 'Invalid time';

  const formatted = new Intl.DateTimeFormat(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date);

  return `${formatted} ${getLocalTimezoneShort()}`;
}

export function toEpochMinutes(isoString: string): number {
  return Math.round(new Date(isoString).getTime() / 60_000);
}

export function formatSignedMinutes(minutes: number): string {
  if (minutes > 0) return `+${minutes} min`;
  if (minutes < 0) return `${minutes} min`;
  return '0 min';
}
