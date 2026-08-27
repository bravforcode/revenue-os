"use client";

import { useEffect, useState, useCallback } from "react";
import { approvals } from "@/lib/api";

const STATUS_COLORS: Record<string, string> = {
  pending: "bg-yellow-100 text-yellow-800",
  approved: "bg-green-100 text-green-800",
  rejected: "bg-red-100 text-red-800",
  expired: "bg-gray-100 text-gray-500",
};

export default function ApprovalsPage() {
  const [data, setData] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [filter, setFilter] = useState("pending");
  const [loading, setLoading] = useState(true);
  const [acting, setActing] = useState<string | null>(null);

  const load = useCallback(() => {
    setLoading(true);
    approvals.list({ status: filter || undefined, limit: 50 })
      .then((r) => { setData(r.approvals); setTotal(r.total); })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [filter]);

  useEffect(() => { load(); }, [load]);

  // Auto-refresh pending every 30s
  useEffect(() => {
    if (filter !== "pending") return;
    const interval = setInterval(load, 30_000);
    return () => clearInterval(interval);
  }, [filter, load]);

  const handleApprove = async (id: string) => {
    setActing(id);
    try {
      await approvals.approve(id, { notes: "Approved from dashboard" });
      load();
    } catch (e) {
      console.error("Failed to approve:", e);
    } finally {
      setActing(null);
    }
  };

  const handleReject = async (id: string) => {
    setActing(id);
    try {
      await approvals.reject(id, { reason: "Rejected from dashboard" });
      load();
    } catch (e) {
      console.error("Failed to reject:", e);
    } finally {
      setActing(null);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">Approvals</h1>
        <p className="text-sm text-gray-500">{total} total • Auto-refreshes every 30s</p>
      </div>

      {/* Filters */}
      <div className="flex gap-2">
        {["pending", "approved", "rejected", "expired", ""].map((s) => (
          <button
            key={s}
            onClick={() => setFilter(s)}
            className={`rounded-lg px-3 py-1.5 text-sm font-medium transition-colors ${
              filter === s
                ? "bg-indigo-600 text-white"
                : "bg-white text-gray-600 hover:bg-gray-50 border border-gray-200"
            }`}
          >
            {s || "All"}
          </button>
        ))}
      </div>

      {/* Cards */}
      <div className="space-y-3">
        {loading ? (
          <div className="rounded-xl border border-gray-200 bg-white p-8 text-center text-gray-400">
            Loading...
          </div>
        ) : data.length === 0 ? (
          <div className="rounded-xl border border-gray-200 bg-white p-8 text-center text-gray-400">
            No approvals found
          </div>
        ) : (
          data.map((a) => (
            <div key={a.id} className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm">
              <div className="flex items-start justify-between">
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <h3 className="text-sm font-semibold text-gray-900">
                      {a.object_type || "Approval"} #{a.object_id?.slice(0, 8)}
                    </h3>
                    <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_COLORS[a.status] || "bg-gray-100 text-gray-800"}`}>
                      {a.status}
                    </span>
                  </div>
                  <p className="text-xs text-gray-500">
                    Requested by {a.requested_by_email || a.requested_by || "system"}
                    {a.channel && ` via ${a.channel}`}
                    {a.notes && ` — ${a.notes}`}
                  </p>
                  {a.created_at && (
                    <p className="text-xs text-gray-400">
                      {new Date(a.created_at).toLocaleString()}
                    </p>
                  )}
                </div>

                {a.status === "pending" && (
                  <div className="flex gap-2">
                    <button
                      onClick={() => handleApprove(a.id)}
                      disabled={acting === a.id}
                      className="rounded-lg bg-green-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-green-700 disabled:opacity-50"
                    >
                      {acting === a.id ? "..." : "✓ Approve"}
                    </button>
                    <button
                      onClick={() => handleReject(a.id)}
                      disabled={acting === a.id}
                      className="rounded-lg bg-red-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-red-700 disabled:opacity-50"
                    >
                      {acting === a.id ? "..." : "✗ Reject"}
                    </button>
                  </div>
                )}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
