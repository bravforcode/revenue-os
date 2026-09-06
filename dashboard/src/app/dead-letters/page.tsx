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
      // Backend returns {items, count} (not {dead_letters, total}).
      .then((r: any) => { setData(r.items || []); setTotal(r.count ?? 0); })
      .catch(() => {})
      .finally(() => setLoading(false));
  };

  useEffect(() => { load(); }, []);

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
            // Item shape mirrors DeadLetterResponse (api/dead_letter.py):
            // callback_id / payload / retry_count / error / created_at.
            // There is no per-item retry endpoint (only retry-all), so
            // rows show the error instead of a Retry button.
            <div key={dl.callback_id} className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm">
              <div className="flex items-start justify-between">
                <div className="space-y-1">
                  <p className="text-sm font-medium text-gray-900 font-mono">
                    {dl.callback_id}
                  </p>
                  <p className="text-xs text-gray-500">
                    Attempt {dl.retry_count || 0}/3
                  </p>
                  {dl.error && (
                    <p className="text-xs text-red-600">{dl.error}</p>
                  )}
                  <p className="text-xs text-gray-400">
                    {dl.created_at ? new Date(dl.created_at).toLocaleString() : "-"}
                  </p>
                </div>
                <span className="rounded-lg bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-700">
                  unmatched
                </span>
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
