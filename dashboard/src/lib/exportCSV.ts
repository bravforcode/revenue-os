/**
 * Client-side CSV export. Builds a UTF-8 BOM-prefixed CSV (so Excel
 * opens Thai text correctly) from an array of plain objects and
 * triggers a browser download. Pure function + DOM download — no
 * network, no mock data.
 */

export interface CSVColumn {
  key: string;
  header: string;
}

function escapeCell(value: unknown): string {
  if (value === null || value === undefined) return "";
  const s = String(value);
  // Quote when the cell contains a comma, quote, or newline (RFC 4180).
  if (/[",\n\r]/.test(s)) return `"${s.replace(/"/g, '""')}"`;
  return s;
}

export function toCSV(rows: Record<string, unknown>[], columns: CSVColumn[]): string {
  const header = columns.map((c) => escapeCell(c.header)).join(",");
  const lines = rows.map((r) => columns.map((c) => escapeCell(r[c.key])).join(","));
  // \uFEFF BOM so Excel detects UTF-8 (Thai customer names / order IDs).
  return "\uFEFF" + [header, ...lines].join("\r\n");
}

export function exportToCSV(
  rows: Record<string, unknown>[],
  filename: string,
  columns: CSVColumn[]
): void {
  const csv = toCSV(rows, columns);
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename.endsWith(".csv") ? filename : `${filename}.csv`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
