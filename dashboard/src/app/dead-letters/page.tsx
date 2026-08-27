"use client";

import { useEffect, useState } from "react";
import { deadLetters } from "@/lib/api";

export default function DeadLettersPage() {
  const [data, setData] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [retrying, setRetrying] = useState<string | null>(null);

  const load = () => {
    setLoading(true);
    deadLetters.list({ limit: 50 })
      .then((r) => { setData(r.dead_letters); setTotal(r.total); })
      .catch(() => {})
      .finally(() => setLoading(false));
  };

  useEffect(() => { load(); }, []);

  const handleRetry = async (id: string) => {
    setRetrying(id);
    try {
      await deadLetters.retry(id);
      load();
    } catch (e) {
      console.error("Retry failed:", e);
    } finally {
      setRetrying(null);
    }
  };

  const handleRetryAll = async () => {
    setRetrying("all");
    try {
      await deadLetters.retryAll();
      load();
    } catch (e) {
      console.error("Retry all failed:", e);
    } finally {
      setRetrying(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Dead Letters</h1>
          <p className="text-sm text-gray-500">{total} unmatched PromptPay callbacks</p>
        </div>
        {total > 0 && (
          <button
            onClick={handleRetryAll}
            disabled={retrying === "all"}
            className="rounded-lg bg-amber-600 px-4 py-2 text-sm font-medium text-white hover:bg-amber-700 disabled:opacity-50"
          >
            {retrying === "all" ? "Retrying..." : `Retry All (${total})`}
          </button>
        )}
      </div>

      <div className="space-y-3">
        {loading ? (
          <div className="rounded-xl border border-gray-200 bg-white p-8 text-center text-gray-400">Loading...</div>
        ) : data.length === 0 ? (
          <div className="rounded-xl border border-gray-200 bg-white p-8 text-center text-gray-400">
            🎉 No unmatched payments — all callbacks reconciled
          </div>
        ) : (
          data.map((dl) => (
            <div key={dl.id} className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm">
              <div className="flex items-start justify-between">
                <div className="space-y-1">
                  <p className="text-sm font-medium text-gray-900">
                    ฿{dl.amount?.toLocaleString()} — {dl.payer_name || "Unknown payer"}
                  </p>
                  <p className="text-xs text-gray-500">
                    Ref: {dl.payment_ref || "—"} • Attempt {dl.retry_count || 0}/3
                  </p>
                  <p className="text-xs text-gray-400">
                    {dl.created_at ? new Date(dl.created_at).toLocaleString() : "—"}
                  </p>
                </div>
                <button
                  onClick={() => handleRetry(dl.id)}
                  disabled={retrying === dl.id}
                  className="rounded-lg border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50"
                >
                  {retrying === dl.id ? "..." : "Retry"}
                </button>
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
