"use client";

import { useEffect, useState } from "react";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export default function AuditPage() {
  const [events, setEvents] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [eventType, setEventType] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    const qs = new URLSearchParams({ limit: "50", ...(eventType ? { event_type: eventType } : {}) });
    // Backend route is GET /api/audit/ returning {logs, count}
    // (not /api/audit/events with {events, total} — that never existed).
    fetch(`${API_BASE}/api/audit?${qs}`, {
      headers: { Authorization: `Bearer ${typeof window !== "undefined" ? localStorage.getItem("access_token") || "" : ""}` },
    })
      .then((r) => r.json())
      .then((d) => { setEvents(d.logs || []); setTotal(d.count ?? d.total ?? 0); })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [eventType]);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">Audit Log</h1>
        <p className="text-sm text-gray-500">{total} events</p>
      </div>

      <div className="flex gap-2">
        {["", "order.created", "order.paid", "approval.approved", "approval.rejected", "refund.created"].map((t) => (
          <button
            key={t}
            onClick={() => setEventType(t)}
            className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
              eventType === t
                ? "bg-indigo-600 text-white"
                : "bg-white text-gray-600 hover:bg-gray-50 border border-gray-200"
            }`}
          >
            {t || "All"}
          </button>
        ))}
      </div>

      {/* Columns mirror the real AuditLog serialize shape
          (api/audit_log.py): event_type / object_type+object_id /
          message / created_at. There is no actor or channel column
          server-side. */}
      <div className="overflow-hidden rounded-xl border border-gray-200 bg-white shadow-sm">
        <table className="min-w-full divide-y divide-gray-200">
          <thead className="bg-gray-50">
            <tr>
              <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Event Type</th>
              <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Object</th>
              <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Message</th>
              <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Time</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100">
            {loading ? (
              <tr><td colSpan={4} className="px-4 py-8 text-center text-gray-400">Loading...</td></tr>
            ) : events.length === 0 ? (
              <tr><td colSpan={4} className="px-4 py-8 text-center text-gray-400">No audit events</td></tr>
            ) : (
              events.map((e) => (
                <tr key={e.id} className="hover:bg-gray-50">
                  <td className="px-4 py-3 text-sm font-mono text-gray-900">{e.event_type}</td>
                  <td className="px-4 py-3 text-sm text-gray-600">{e.object_type || "-"} {e.object_id ? `#${String(e.object_id).slice(0, 8)}` : ""}</td>
                  <td className="px-4 py-3 text-sm text-gray-600">{e.message || "-"}</td>
                  <td className="px-4 py-3 text-sm text-gray-500">
                    {e.created_at ? new Date(e.created_at).toLocaleString() : "-"}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
