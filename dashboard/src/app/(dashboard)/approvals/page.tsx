"use client";

import { useEffect, useState } from "react";
import { approvals as approvalsApi } from "@/lib/api";

interface Approval {
  id: string;
  status: string;
  requested_by: string;
  notes?: string;
  created_at: string;
  decided_at?: string;
}

function StatusBadge({ status }: { status: string }) {
  const colors: Record<string, string> = {
    pending: "bg-amber-50 text-amber-700 dark:bg-amber-900/30 dark:text-amber-400",
    approved: "bg-emerald-50 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-400",
    rejected: "bg-red-50 text-red-700 dark:bg-red-900/30 dark:text-red-400",
  };
  return <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${colors[status] || "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-400"}`}>{status}</span>;
}

export default function ApprovalsPage() {
  const [items, setItems] = useState<Approval[]>([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState("pending");
  const [actionModal, setActionModal] = useState<{ id: string; action: "approve" | "reject" } | null>(null);
  const [notes, setNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [policy, setPolicy] = useState<{ enabled: boolean; object_types: string[]; agents: string[] } | null>(null);

  const fetchApprovals = () => {
    setLoading(true);
    const params: { status?: string; limit?: number } = { limit: 50 };
    if (filter !== "all") params.status = filter;
    // Phase 5+ fix: use the api.ts helper (which injects the
    // Authorization header from localStorage) instead of raw fetch.
    approvalsApi.list(params)
      .then((d) => setItems((d as any).approvals || []))
      .catch(() => {})
      .finally(() => setLoading(false));
  };

  useEffect(() => { fetchApprovals(); }, [filter]);

  useEffect(() => {
    approvalsApi.policy().then(setPolicy).catch(() => {});
  }, []);

  const handleAction = async () => {
    if (!actionModal) return;
    setSubmitting(true);
    try {
      // Phase 5+ fix: use api.ts helper (injects Authorization
      // header) instead of raw fetch - without it, POST returned
      // 401 and the change silently failed.
      // Reject requires a reason (backend 400s otherwise) — the
      // notes field doubles as the reason for rejections.
      if (actionModal.action === "approve") {
        await approvalsApi.approve(actionModal.id, { notes: notes || undefined });
      } else {
        await approvalsApi.reject(actionModal.id, { reason: notes, notes: notes || undefined });
      }
      setActionModal(null);
      setNotes("");
      fetchApprovals();
    } catch {
      // ignore
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">Approvals</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">Review and manage pending approvals</p>
      </div>

      {/* Filters */}
      {policy?.enabled && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800 dark:border-emerald-900/40 dark:bg-emerald-900/20 dark:text-emerald-300">
          Auto-approve is ON — matching items skip this queue:{" "}
          {policy.object_types.length > 0 && (
            <span>types: {policy.object_types.join(", ")}</span>
          )}
          {policy.object_types.length > 0 && policy.agents.length > 0 && <span>; </span>}
          {policy.agents.length > 0 && (
            <span>agents: {policy.agents.join(", ")}</span>
          )}
        </div>
      )}
      <div className="flex gap-2">
        {["pending", "approved", "rejected", "all"].map((f) => (
          <button
            key={f}
            onClick={() => setFilter(f)}
            className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-all ${
              filter === f
                ? "bg-brand-600 text-white shadow-sm shadow-brand-500/25"
                : "bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-400 dark:hover:bg-slate-700"
            }`}
          >
            {f.charAt(0).toUpperCase() + f.slice(1)}
          </button>
        ))}
      </div>

      {/* Approvals List */}
      <div className="space-y-3">
        {loading ? (
          <div className="rounded-xl border border-slate-200 bg-white p-8 text-center dark:border-slate-700 dark:bg-slate-800">
            <div className="text-slate-400">Loading...</div>
          </div>
        ) : items.length === 0 ? (
          <div className="rounded-xl border border-slate-200 bg-white p-8 text-center dark:border-slate-700 dark:bg-slate-800">
            <p className="text-sm text-slate-500 dark:text-slate-400">
              {filter === "pending" ? "No pending approvals — all caught up!" : `No ${filter} approvals found.`}
            </p>
          </div>
        ) : (
          items.map((a) => (
            <div key={a.id} className="card-hover rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-700 dark:bg-slate-800">
              <div className="flex items-start justify-between gap-4">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <StatusBadge status={a.status} />
                    <span className="text-xs text-slate-400">{new Date(a.created_at).toLocaleString()}</span>
                  </div>
                  <p className="mt-2 text-sm text-slate-700 dark:text-slate-300">
                    Requested by <span className="font-medium">{a.requested_by || "Unknown"}</span>
                  </p>
                  {a.notes && (
                    <p className="mt-1 text-xs text-slate-500 dark:text-slate-400 italic">&ldquo;{a.notes}&rdquo;</p>
                  )}
                  {a.decided_at && (
                    <p className="mt-1 text-xs text-slate-400">Decided {new Date(a.decided_at).toLocaleString()}</p>
                  )}
                </div>
                {a.status === "pending" && (
                  <div className="flex gap-2">
                    <button
                      onClick={() => setActionModal({ id: a.id, action: "approve" })}
                      className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-700 transition-colors"
                    >
                      ✓ Approve
                    </button>
                    <button
                      onClick={() => setActionModal({ id: a.id, action: "reject" })}
                      className="rounded-lg bg-red-50 px-3 py-1.5 text-xs font-medium text-red-700 hover:bg-red-100 transition-colors dark:bg-red-900/30 dark:text-red-400"
                    >
                      ✕ Reject
                    </button>
                  </div>
                )}
              </div>
            </div>
          ))
        )}
      </div>

      {/* Action Modal */}
      {actionModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm">
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-700 dark:bg-slate-800">
            <h3 className="text-lg font-semibold text-slate-900 dark:text-white">
              {actionModal.action === "approve" ? "✓ Approve" : "✕ Reject"} Approval
            </h3>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              {actionModal.action === "approve"
                ? "This approval will be granted."
                : "This approval will be rejected."}
            </p>
            <textarea
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder={actionModal.action === "approve" ? "Add notes (optional)..." : "Rejection reason (required)..."}
              className="mt-4 w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm outline-none focus:border-brand-500 focus:ring-2 focus:ring-brand-500/20 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100"
              rows={3}
            />
            <div className="mt-4 flex justify-end gap-2">
              <button
                onClick={() => { setActionModal(null); setNotes(""); }}
                className="rounded-lg px-4 py-2 text-sm font-medium text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-700"
              >
                Cancel
              </button>
              <button
                onClick={handleAction}
                disabled={submitting}
                className={`rounded-lg px-4 py-2 text-sm font-medium text-white transition-colors disabled:opacity-50 ${
                  actionModal.action === "approve"
                    ? "bg-emerald-600 hover:bg-emerald-700"
                    : "bg-red-600 hover:bg-red-700"
                }`}
              >
                {submitting ? "Saving..." : actionModal.action === "approve" ? "Approve" : "Reject"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
