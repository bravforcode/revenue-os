"use client";

import { useEffect, useState } from "react";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function useAuthHeaders() {
  const token = typeof window !== "undefined" ? localStorage.getItem("access_token") || "" : "";
  return { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
}

export default function SettingsPage() {
  const [apiKeys, setApiKeys] = useState<any[]>([]);
  const [newKeyName, setNewKeyName] = useState("");
  const [newKeyScope, setNewKeyScope] = useState("read");
  const [createdKey, setCreatedKey] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const headers = useAuthHeaders();

  const loadKeys = () => {
    setLoading(true);
    fetch(`${API_BASE}/api/apikeys`, { headers })
      .then((r) => r.json())
      .then((d) => setApiKeys(d.api_keys || []))
      .catch(() => {})
      .finally(() => setLoading(false));
  };

  useEffect(() => { loadKeys(); }, []);

  const createKey = async () => {
    if (!newKeyName) return;
    try {
      const res = await fetch(`${API_BASE}/api/apikeys`, {
        method: "POST",
        headers,
        body: JSON.stringify({ name: newKeyName, scopes: [newKeyScope] }),
      });
      const data = await res.json();
      setCreatedKey(data.key);
      setNewKeyName("");
      loadKeys();
    } catch (e) {
      console.error("Failed to create key:", e);
    }
  };

  const revokeKey = async (id: string) => {
    if (!confirm("Revoke this API key?")) return;
    try {
      await fetch(`${API_BASE}/api/apikeys/${id}`, { method: "DELETE", headers });
      loadKeys();
    } catch (e) {
      console.error("Failed to revoke key:", e);
    }
  };

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold text-gray-900">Settings</h1>

      {/* API Keys */}
      <div className="rounded-xl border border-gray-200 bg-white p-6 shadow-sm">
        <h2 className="text-lg font-semibold text-gray-900">API Keys</h2>
        <p className="mt-1 text-sm text-gray-500">Manage API keys for external integrations</p>

        {createdKey && (
          <div className="mt-4 rounded-lg border border-green-200 bg-green-50 p-4">
            <p className="text-sm font-medium text-green-800">New API key created — copy it now, it won't be shown again:</p>
            <code className="mt-2 block rounded bg-green-100 p-2 text-sm text-green-900 break-all">{createdKey}</code>
            <button
              onClick={() => { navigator.clipboard.writeText(createdKey); setCreatedKey(null); }}
              className="mt-2 text-sm text-green-700 underline"
            >
              Copy & dismiss
            </button>
          </div>
        )}

        <div className="mt-4 flex gap-2">
          <input
            type="text"
            placeholder="Key name"
            value={newKeyName}
            onChange={(e) => setNewKeyName(e.target.value)}
            className="rounded-lg border border-gray-200 px-3 py-2 text-sm"
          />
          <select
            value={newKeyScope}
            onChange={(e) => setNewKeyScope(e.target.value)}
            className="rounded-lg border border-gray-200 px-3 py-2 text-sm"
          >
            <option value="read">Read Only</option>
            <option value="write">Read/Write</option>
            <option value="admin">Admin</option>
          </select>
          <button
            onClick={createKey}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700"
          >
            Create Key
          </button>
        </div>

        <div className="mt-4 space-y-2">
          {loading ? (
            <p className="text-sm text-gray-400">Loading...</p>
          ) : apiKeys.length === 0 ? (
            <p className="text-sm text-gray-400 italic">No API keys yet</p>
          ) : (
            apiKeys.map((k) => (
              <div key={k.id} className="flex items-center justify-between rounded-lg border border-gray-100 p-3">
                <div>
                  <p className="text-sm font-medium text-gray-900">{k.name}</p>
                  <p className="text-xs text-gray-500">
                    Scopes: {k.scopes?.join(", ") || "—"} •
                    Created: {k.created_at ? new Date(k.created_at).toLocaleDateString() : "—"}
                    {k.last_used_at && ` • Last used: ${new Date(k.last_used_at).toLocaleDateString()}`}
                  </p>
                </div>
                <button
                  onClick={() => revokeKey(k.id)}
                  className="text-xs text-red-600 hover:text-red-800"
                >
                  Revoke
                </button>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
