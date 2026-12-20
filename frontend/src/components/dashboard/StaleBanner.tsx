import { AlertTriangle } from 'lucide-react';
import type { SourceProvenance } from '../../types/api';

interface StaleBannerProps {
  source: SourceProvenance;
}

export function StaleBanner({ source }: StaleBannerProps) {
  if (source.freshness !== 'STALE') return null;

  return (
    <div
      role="status"
      className="rounded-xl border border-orange-300 bg-orange-50 px-4 py-3 flex items-start gap-3 text-sm text-orange-950"
    >
      <AlertTriangle className="h-5 w-5 text-orange-600 shrink-0 mt-0.5" />
      <div>
        <span className="font-semibold">Notice:</span> Arrival estimate is based on an older
        update; verify final train timing with official railway status or NTES.
      </div>
    </div>
  );
}
