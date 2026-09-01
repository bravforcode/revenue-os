"use client";

import { useEffect, useState } from "react";
import { auth, apiKeys, oauthClients } from "@/lib/api";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm dark:border-gray-700 dark:bg-gray-800">
      <h2 className="mb-4 text-lg font-semibold text-gray-900 dark:text-gray-100">{title}</h2>
      {children}
    </div>
  );
}

function InfoRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between py-2 border-b border-gray-100 dark:border-gray-700 last:border-0">
      <span className="text-sm text-gray-500 dark:text-gray-400">{label}</span>
      <span className="text-sm font-medium text-gray-900 dark:text-gray-100">{value}</span>
    </div>
  );
}

export default function SettingsPage() {
  const [user, setUser] = useState<any>(null);
  const [apiKeys, setApiKeys] = useState<any[]>([]);
  const [oauthClients, setOauthClients] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [newKeyName, setNewKeyName] = useState("");
  const [newKeyResult, setNewKeyResult] = useState<string | null>(null);

  useEffect(() => {
    setLoading(true);
    // Phase 5+ fix: use the api.ts helpers (which inject the
    // Authorization header from localStorage) instead of raw fetch.
    Promise.all([
      auth.me().catch(() => null),
      apiKeys.list().catch(() => ({ keys: [] })),
      oauthClients.list().catch(() => ({ clients: [] })),
    ]).then(([userData, keysData, clientsData]) => {
      setUser(userData);
      setApiKeys((keysData as any).keys || (keysData as any) || []);
      setOauthClients((clientsData as any).clients || (clientsData as any) || []);
    }).finally(() => setLoading(false));
  }, []);

  const handleCreateKey = async () => {
    if (!newKeyName.trim()) return;
    try {
      // Phase 5+ fix: use api.ts helper (centralized auth header).
      const data = await apiKeys.create({
        name: newKeyName, scopes: ["read", "write"],
      }) as any;
      if (data.key) {
        setNewKeyResult(data.key);
        setApiKeys((prev) => [...prev, { id: data.id || Date.now(), name: newKeyName, created_at: new Date().toISOString() }]);
        setNewKeyName("");
      }
    } catch {
      // ignore
    }
  };

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <div className="text-gray-400">Loading settings...</div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold text-gray-900 dark:text-gray-100">Settings</h1>

      {/* User Info */}
      <Section title="👤 User Profile">
        {user ? (
          <div className="space-y-1">
            <InfoRow label="Name" value={user.full_name || user.name || "—"} />
            <InfoRow label="Email" value={user.email || "—"} />
            <InfoRow label="Role" value={user.role || "—"} />
            <InfoRow label="User ID" value={user.id || "—"} />
          </div>
        ) : (
          <p className="text-sm text-gray-500 dark:text-gray-400">Not logged in</p>
        )}
      </Section>

      {/* API Keys */}
      <Section title="🔑 API Keys">
        <div className="space-y-4">
          {newKeyResult && (
            <div className="rounded-lg border border-green-200 bg-green-50 p-3 dark:border-green-800 dark:bg-green-900/30">
              <p className="text-sm font-medium text-green-800 dark:text-green-300">New API key created (copy it now, it won&apos;t be shown again):</p>
              <code className="mt-1 block rounded bg-green-100 px-2 py-1 text-xs font-mono break-all dark:bg-green-900/50">
                {newKeyResult}
              </code>
            </div>
          )}

          <div className="flex gap-2">
            <input
              type="text"
              placeholder="Key name (e.g., 'My Integration')"
              value={newKeyName}
              onChange={(e) => setNewKeyName(e.target.value)}
              className="flex-1 rounded-lg border border-gray-200 bg-white px-4 py-2 text-sm outline-none focus:border-indigo-500 dark:border-gray-600 dark:bg-gray-700 dark:text-gray-100"
            />
            <button
              onClick={handleCreateKey}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 transition-colors"
            >
              Create Key
            </button>
          </div>

          {apiKeys.length > 0 ? (
            <div className="overflow-hidden rounded-lg border border-gray-200 dark:border-gray-700">
              <table className="min-w-full divide-y divide-gray-200 dark:divide-gray-700">
                <thead className="bg-gray-50 dark:bg-gray-700">
                  <tr>
                    <th className="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase dark:text-gray-400">Name</th>
                    <th className="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase dark:text-gray-400">Key</th>
                    <th className="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase dark:text-gray-400">Created</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100 dark:divide-gray-700">
                  {apiKeys.map((k: any, i: number) => (
                    <tr key={k.id || i}>
                      <td className="px-4 py-2 text-sm text-gray-900 dark:text-gray-100">{k.name || `Key ${i + 1}`}</td>
                      <td className="px-4 py-2 text-sm font-mono text-gray-600 dark:text-gray-400">{k.key_prefix ? `${k.key_prefix}...` : "••••••••"}</td>
                      <td className="px-4 py-2 text-sm text-gray-500 dark:text-gray-400">
                        {k.created_at ? new Date(k.created_at).toLocaleDateString() : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-sm text-gray-500 dark:text-gray-400">No API keys yet. Create one above.</p>
          )}
        </div>
      </Section>

      {/* OAuth2 Clients */}
      <Section title="🔐 OAuth2 Clients">
        {oauthClients.length > 0 ? (
          <div className="overflow-hidden rounded-lg border border-gray-200 dark:border-gray-700">
            <table className="min-w-full divide-y divide-gray-200 dark:divide-gray-700">
              <thead className="bg-gray-50 dark:bg-gray-700">
                <tr>
                  <th className="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase dark:text-gray-400">Name</th>
                  <th className="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase dark:text-gray-400">Client ID</th>
                  <th className="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase dark:text-gray-400">Type</th>
                  <th className="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase dark:text-gray-400">Scopes</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100 dark:divide-gray-700">
                {oauthClients.map((c: any, i: number) => (
                  <tr key={c.client_id || i}>
                    <td className="px-4 py-2 text-sm text-gray-900 dark:text-gray-100">{c.client_name || "—"}</td>
                    <td className="px-4 py-2 text-sm font-mono text-gray-600 dark:text-gray-400">{c.client_id?.slice(0, 16)}...</td>
                    <td className="px-4 py-2 text-sm text-gray-600 dark:text-gray-400">
                      {c.is_confidential ? "Confidential" : "Public"}
                    </td>
                    <td className="px-4 py-2 text-sm text-gray-600 dark:text-gray-400">
                      {c.scopes?.join(", ") || "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-sm text-gray-500 dark:text-gray-400">No OAuth2 clients registered.</p>
        )}
      </Section>

      {/* System Info */}
      <Section title="ℹ️ System">
        <div className="space-y-1">
          <InfoRow label="Version" value="Revenue OS v1.0" />
          <InfoRow label="API Base" value={API_BASE} />
          <InfoRow label="Dashboard" value="http://localhost:3001" />
          <InfoRow label="Environment" value={process.env.NODE_ENV || "development"} />
        </div>
      </Section>
    </div>
  );
}
