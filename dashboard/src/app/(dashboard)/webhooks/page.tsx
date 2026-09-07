"use client";

import { useEffect, useState } from "react";
import { webhooks } from "@/lib/api";

export default function WebhooksPage() {
  const [events, setEvents] = useState<any[]>([]);
  const [stats, setStats] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([
      webhooks.logs({ limit: 50 }),
      webhooks.stats(),
    ])
      // Backend stats shape is {by_provider, by_status, total_errors};
      // derive the card numbers from by_status here.
      .then(([logs, s]: any[]) => {
        setEvents(logs.events);
        const byStatus: Record<string, number> = s.by_status || {};
        const total = Object.values(byStatus).reduce((a: number, b: number) => a + b, 0);
        const successful = byStatus.processed || 0;
        const failed = byStatus.failed || 0;
        setStats({ total, successful, failed, pending_retry: total - successful - failed });
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold text-gray-900">Webhook Events</h1>

      {/* Stats */}
      {stats && (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          <div className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm">
            <p className="text-sm text-gray-500">Total Events</p>
            <p className="mt-1 text-2xl font-bold text-gray-900">{stats.total || 0}</p>
          </div>
          <div className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm">
            <p className="text-sm text-gray-500">Successful</p>
            <p className="mt-1 text-2xl font-bold text-green-600">{stats.successful || 0}</p>
          </div>
          <div className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm">
            <p className="text-sm text-gray-500">Failed</p>
            <p className="mt-1 text-2xl font-bold text-red-600">{stats.failed || 0}</p>
          </div>
          <div className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm">
            <p className="text-sm text-gray-500">Pending Retry</p>
            <p className="mt-1 text-2xl font-bold text-amber-600">{stats.pending_retry || 0}</p>
          </div>
        </div>
      )}

      {/* Event List */}
      <div className="overflow-hidden rounded-xl border border-gray-200 bg-white shadow-sm">
        <table className="min-w-full divide-y divide-gray-200">
          <thead className="bg-gray-50">
            <tr>
              <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Source</th>
              <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Event</th>
              <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Status</th>
              <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Time</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100">
            {loading ? (
              <tr><td colSpan={4} className="px-4 py-8 text-center text-gray-400">Loading...</td></tr>
            ) : events.length === 0 ? (
              <tr><td colSpan={4} className="px-4 py-8 text-center text-gray-400">No events</td></tr>
            ) : (
              events.map((e) => (
                <tr key={e.id} className="hover:bg-gray-50">
                  <td className="px-4 py-3 text-sm text-gray-600">{e.source || e.platform || "—"}</td>
                  <td className="px-4 py-3 text-sm font-mono text-gray-900">{e.event_type || "—"}</td>
                  <td className="px-4 py-3">
                    <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${
                      e.status === "processed" ? "bg-green-100 text-green-800" :
                      e.status === "failed" ? "bg-red-100 text-red-800" :
                      "bg-gray-100 text-gray-800"
                    }`}>
                      {e.status || "pending"}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-sm text-gray-500">
                    {e.received_at ? new Date(e.received_at).toLocaleString() : "-"}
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
