import helplineFixture from '../data/railway_helplines.json';
import type {
  HelplineChannelItem,
  HelplineDirectoryResponse,
  OfflineSmsCommand,
  RiskBand,
} from '../types/api';

const STATION_STD_CODES: Record<string, string> = helplineFixture.station_std_codes ?? {};

export function lookupStationStdCode(stationCode?: string | null): string | null {
  if (!stationCode) return null;
  const clean = stationCode.trim().toUpperCase();
  return clean ? (STATION_STD_CODES[clean] ?? null) : null;
}

export function buildStaticHelplineDirectory(params?: {
  trainId?: string | null;
  stationCode?: string | null;
  riskBand?: RiskBand | null;
}): HelplineDirectoryResponse {
  const cleanTrain = (params?.trainId ?? '').trim().toUpperCase();
  const cleanStation = (params?.stationCode ?? '').trim().toUpperCase();
  const hasJourney = Boolean(cleanTrain || cleanStation);

  const trainToken = cleanTrain || '<TRAIN-NO>';
  const stdCode = cleanStation ? lookupStationStdCode(cleanStation) : null;
  const stdToken = stdCode || '<STD-CODE>';
  const stationLabel = cleanStation || null;

  const isConnectionTrouble =
    params?.riskBand === 'AT_RISK' ||
    params?.riskBand === 'HIGH_RISK' ||
    params?.riskBand === 'DEPARTED';

  const channels: HelplineChannelItem[] = helplineFixture.channels.map((ch) => ({
    ...ch,
    email: 'email' in ch ? ch.email : null,
    portal_url: 'portal_url' in ch ? ch.portal_url : null,
  }));

  let recommended_channel_id = '139_emergency';
  let recommended_reason: string;
  if (isConnectionTrouble && params?.riskBand) {
    recommended_channel_id = '14646_irctc';
    recommended_reason =
      `Connection is ${params.riskBand}: dial IRCTC 14646 or review cancellation & TDR rules ` +
      `(${helplineFixture.portals.refund_rules_url}), or dial 139 for station enquiry` +
      (stationLabel ? ` near ${stationLabel}.` : '.');
  } else if (hasJourney) {
    recommended_reason =
      `Unified Indian Railways helpline 139 covers live train enquiry, coach assistance, ` +
      `and Press 1 emergency help for ${trainToken}` +
      (stationLabel ? ` near ${stationLabel}.` : '.');
  } else {
    recommended_reason =
      'Plan a journey to pre-fill your train & station. Dial 139 for Railways help or 14646 for IRCTC booking/TDR support.';
  }

  const spotCmd = `SPOT ${trainToken}`;
  const adCmd = `AD ${trainToken} ${stdToken}`;
  const adDescription =
    stdCode && stationLabel
      ? `Check arrival/departure of ${trainToken} using station STD code ${stdCode} (${stationLabel}).`
      : "Replace <STD-CODE> with the station's telephone STD code (e.g. 011 Delhi, 0512 Kanpur, 040 Hyderabad), not the station letters.";

  const sms_commands: OfflineSmsCommand[] = [
    {
      id: 'spot',
      label: 'Live Running Status (Offline SMS)',
      command_text: spotCmd,
      sms_uri: `sms:139?body=${encodeURIComponent(spotCmd)}`,
      description: cleanTrain
        ? `Send to 139 without internet to check train ${cleanTrain}.`
        : 'Plan a journey to pre-fill, or replace <TRAIN-NO> with your 5-digit train number.',
    },
    {
      id: 'ad',
      label: 'Station Arrival/Departure (Offline SMS)',
      command_text: adCmd,
      sms_uri: `sms:139?body=${encodeURIComponent(adCmd)}`,
      description: adDescription,
    },
  ];

  const summaryParts = [
    cleanTrain ? `Train: ${cleanTrain}` : 'Train: (Plan a journey to pre-fill)',
    stationLabel ? `Station / Hub: ${stationLabel}` : 'Station: (Not selected)',
  ];
  if (params?.riskBand) {
    summaryParts.push(`Connection Status: ${params.riskBand}`);
  }
  summaryParts.push('Issue: Assistance requested via RailETA.');

  const mailtoSubject = encodeURIComponent(
    `IRCTC TDR / Assistance - Train ${trainToken}` + (stationLabel ? ` (${stationLabel})` : '')
  );
  const mailtoBody = encodeURIComponent(
    'Hello IRCTC Support (sent from my IRCTC-registered email ID),\n\n' +
      `Train Number: ${trainToken}\n` +
      `Station: ${stationLabel || '<Station>'}\n` +
      (params?.riskBand ? `Connection Status: ${params.riskBand}\n` : '') +
      `Refund / TDR Rules Reference: ${helplineFixture.portals.refund_rules_url}\n\n` +
      'Please assist with TDR / train delay guidance.\n'
  );

  return {
    status: 'OK',
    has_journey_context: hasJourney,
    resolved_std_code: stdCode,
    recommended_channel_id,
    recommended_reason,
    channels,
    sms_commands,
    railmadad_url: helplineFixture.portals.railmadad_url,
    irctc_equery_url: helplineFixture.portals.irctc_equery_url,
    irctc_tdr_email: helplineFixture.portals.irctc_tdr_email,
    refund_rules_url: helplineFixture.portals.refund_rules_url,
    mailto_tdr_uri: `mailto:${helplineFixture.portals.irctc_tdr_email}?subject=${mailtoSubject}&body=${mailtoBody}`,
    prefilled_complaint_summary: summaryParts.join(' | '),
    spoken_script:
      'To contact Indian Railways' +
      (cleanTrain ? ` for train ${cleanTrain}` : '') +
      (stationLabel ? ` near ${stationLabel}` : '') +
      ', dial 139. Press 1 for medical or security emergencies, Press 2 for train enquiry. ' +
      'For IRCTC e-ticket and TDR refund questions, call 14646 or email etickets@irctc.co.in from your registered email ID.',
  };
}

export function buildPnrSmsCommand(pnrDigits: string): OfflineSmsCommand {
  const digits = pnrDigits.replace(/\D/g, '').slice(0, 10);
  const ready = digits.length === 10;
  const cmd = ready ? `PNR ${digits}` : 'PNR <10-digit-PNR>';
  return {
    id: 'pnr',
    label: 'PNR Check (Offline SMS — Client-side Only)',
    command_text: cmd,
    sms_uri: `sms:139?body=${encodeURIComponent(cmd)}`,
    description: ready
      ? 'Ready to send to 139 via SMS (PNR stays on your device and is never sent to RailETA servers).'
      : 'Enter a 10-digit PNR locally to generate the offline 139 SMS QR and link.',
  };
}

export function redactPiiText(text: string): string {
  if (!text) return '';
  return text
    .replace(/\b([A-Za-z0-9._%+-])[^@\s]*(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b/g, '$1***$2')
    .replace(/(?<!\d)(?:\+?91[\s-]?)?([6-9]\d{9})(?!\d)/g, (_m, g1: string) => `+91******${g1.slice(-4)}`)
    .replace(/(?<!\d)\d{10}(?!\d)/g, (m) => `******${m.slice(-4)}`);
}
