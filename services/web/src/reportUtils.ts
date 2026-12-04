export type ReportTextPart =
  | { type: "text"; value: string }
  | { type: "citation"; evidenceId: string };

export function stripEvidenceMarkers(text: string): string {
  return text
    .replace(/\[ev:[^\]]+\]/g, "")
    .replace(/[#*`]/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

export function formatClock(ms: number): string {
  const total = Math.max(Math.floor(ms / 1000), 0);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  return hours
    ? `${hours}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`
    : `${minutes}:${String(seconds).padStart(2, "0")}`;
}

export function splitEvidenceMarkers(text: string): ReportTextPart[] {
  return text
    .split(/(\[ev:[0-9a-fA-F-]{8,}\])/g)
    .filter((part) => part.length > 0)
    .map((part) => {
      const match = part.match(/^\[ev:([0-9a-fA-F-]{8,})\]$/);
      return match
        ? { type: "citation" as const, evidenceId: match[1] }
        : { type: "text" as const, value: part };
    });
}
