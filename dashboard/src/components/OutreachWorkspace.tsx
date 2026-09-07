"use client";
import React, { FormEvent, useCallback, useEffect, useState } from "react";
import {
  BillingStatus,
  Campaign,
  Capabilities,
  Channel,
  Connection,
  Contact,
  Deal,
  Lead,
  Message,
  outreachRequest as api,
  safeExternalUrl,
} from "@/lib/outreachApi";
import "./outreach.css";

type View = "leads" | "outreach" | "pipeline" | "integrations";
const titles: Record<View, [string, string]> = {
  leads: [
    "Leads",
    "Keep contact evidence beside every prospect. Imported leads start paused.",
  ],
  outreach: [
    "Outreach",
    "Review every message. Replies pause follow-ups; day 14 needs manual review.",
  ],
  pipeline: [
    "Pipeline",
    "Qualify conversations, share your own checkout link, record the outcome.",
  ],
  integrations: [
    "Integrations",
    "Connect merchant accounts. Credentials stay encrypted and are never returned.",
  ],
};
const channels: Channel[] = [
  "email",
  "line",
  "messenger",
  "instagram",
  "whatsapp",
  "x",
];
const publishers = [
  "facebook",
  "tiktok",
  "threads",
  "linkedin",
  "pinterest",
  "youtube",
];
function Field({
  label,
  name,
  type = "text",
  required = false,
  ...rest
}: {
  label: string;
  name: string;
  type?: string;
  required?: boolean;
} & React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <label className="outreach-field">
      {label}
      <input name={name} type={type} required={required} {...rest} />
    </label>
  );
}
function Badge({ children }: { children: React.ReactNode }) {
  return <span className="outreach-badge">{children}</span>;
}
function values(event: FormEvent<HTMLFormElement>) {
  event.preventDefault();
  return new FormData(event.currentTarget);
}
function str(data: FormData, key: string) {
  return String(data.get(key) || "").trim();
}

export function OutreachWorkspace({ view }: { view: View }) {
  const [leads, setLeads] = useState<Lead[]>([]),
    [connections, setConnections] = useState<Connection[]>([]);
  const [campaigns, setCampaigns] = useState<Campaign[]>([]),
    [deals, setDeals] = useState<Deal[]>([]);
  const [caps, setCaps] = useState<Capabilities | null>(null),
    [billing, setBilling] = useState<BillingStatus | null>(null);
  const [selected, setSelected] = useState(""),
    [contacts, setContacts] = useState<Contact[]>([]),
    [messages, setMessages] = useState<Message[]>([]);
  const [conversationLead, setConversationLead] = useState("");
  const [conversationVersion, setConversationVersion] = useState(0);
  const [leadOffset, setLeadOffset] = useState(0);
  const [loading, setLoading] = useState(true),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useState("");
  const refresh = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      if (view === "integrations") {
        const [co, ca, bi] = await Promise.all([
          api<Connection[]>("/connections"),
          api<Capabilities>("/capabilities"),
          api<BillingStatus>("/billing/status"),
        ]);
        setConnections(co);
        setCaps(ca);
        setBilling(bi);
      } else {
        const ls = await api<Lead[]>(
          leadOffset ? `/leads?limit=100&offset=${leadOffset}` : "/leads",
        );
        setLeads(ls);
        if (view === "pipeline") setDeals(await api<Deal[]>("/deals"));
        if (view === "outreach") {
          const [co, ca] = await Promise.all([
            api<Connection[]>("/connections"),
            api<Campaign[]>("/campaigns"),
          ]);
          setConnections(co);
          setCampaigns(ca);
        }
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load workspace.");
    } finally {
      setLoading(false);
    }
  }, [view, leadOffset]);
  useEffect(() => {
    void refresh();
  }, [refresh]);
  useEffect(() => {
    let active = true;
    setContacts([]);
    setMessages([]);
    setConversationLead("");
    if (selected)
      void Promise.all([
        api<Contact[]>(`/leads/${selected}/contacts`),
        api<Message[]>(`/leads/${selected}/messages`),
      ])
        .then(([co, ms]) => {
          if (!active) return;
          setContacts(co);
          setMessages(ms);
          setConversationLead(selected);
        })
        .catch((e) => {
          if (active) setError(e.message);
        });
    return () => {
      active = false;
    };
  }, [selected, conversationVersion]);
  async function act(action: () => Promise<unknown>, success: string) {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
      setNotice(success);
      await refresh();
      setConversationVersion((value) => value + 1);
    } catch (e) {
      setError(
        e instanceof Error
          ? e.message
          : "Action failed. Refresh and try again.",
      );
    } finally {
      setBusy(false);
    }
  }
  function leadSelect() {
    return (
      <label className="outreach-field">
        Lead
        <select
          aria-label="Lead"
          value={selected}
          disabled={busy || loading}
          onChange={(e) => setSelected(e.target.value)}
          required
        >
          <option value="">Choose a lead</option>
          {leads.map((l) => (
            <option key={l.id} value={l.id}>
              {l.company || l.name || l.email || l.id}
            </option>
          ))}
        </select>
      </label>
    );
  }
  const current = leads.find((l) => l.id === selected);
  const visibleMessages = conversationLead === selected ? messages : [];
  const visibleContacts = conversationLead === selected ? contacts : [];
  return (
    <section className="outreach-workspace" aria-busy={loading || busy}>
      <header className="outreach-header">
        <div>
          <p className="outreach-kicker">Merchant workspace / Revenue OS 2</p>
          <h1>{titles[view][0]}</h1>
          <p>{titles[view][1]}</p>
        </div>
        <button
          type="button"
          onClick={() => void refresh()}
          disabled={loading || busy}
        >
          Refresh
        </button>
      </header>
      {error && (
        <p role="alert" className="outreach-error">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="outreach-notice">
          {notice}
        </p>
      )}
      {loading && <p role="status">Loading workspace…</p>}
      {view !== "integrations" && (
        <nav className="outreach-actions" aria-label="Lead pages">
          <button
            disabled={busy || loading || leadOffset === 0}
            onClick={() => {
              setSelected("");
              setLeadOffset((value) => Math.max(0, value - 100));
            }}
          >
            Previous leads
          </button>
          <span>Lead page {Math.floor(leadOffset / 100) + 1}</span>
          <button
            disabled={busy || loading || leads.length < 100}
            onClick={() => {
              setSelected("");
              setLeadOffset((value) => value + 100);
            }}
          >
            Next leads
          </button>
        </nav>
      )}
      {view === "leads" && (
        <>
          <div className="outreach-grid">
            <form
              className="outreach-panel"
              onSubmit={(e) => {
                const d = values(e);
                void act(
                  () =>
                    api("/leads", {
                      email: str(d, "email") || null,
                      name: str(d, "name") || null,
                      company: str(d, "company") || null,
                      timezone: str(d, "timezone") || null,
                      country: str(d, "country") || null,
                      source: "merchant_import",
                    }),
                  "Lead added. Add contact permission before drafting.",
                );
              }}
            >
              <h2>Add prospect</h2>
              <Field label="Email" name="email" type="email" />
              <Field label="Name" name="name" />
              <Field label="Company" name="company" />
              <Field
                label="Country code"
                name="country"
                placeholder="TH"
                maxLength={2}
              />
              <Field
                label="Recipient timezone"
                name="timezone"
                placeholder="Asia/Bangkok"
              />
              <button disabled={busy}>Add lead</button>
            </form>
            <div className="outreach-panel">
              <h2>Permission is separate</h2>
              <p>
                Public profiles and imports do not grant consent. Record where
                this person agreed to be contacted before outreach.
              </p>
              {leadSelect()}
              {selected && (
                <ContactForm
                  key={selected}
                  leadId={selected}
                  busy={busy}
                  act={act}
                />
              )}
            </div>
          </div>
          <div className="outreach-panel">
            <details>
              <summary>Bulk import leads (JSON)</summary>
              <form
                onSubmit={(e) => {
                  const d = values(e);
                  void act(async () => {
                    const leads: unknown = JSON.parse(str(d, "import"));
                    if (
                      !Array.isArray(leads) ||
                      !leads.length ||
                      leads.length > 500
                    )
                      throw new Error("Provide a JSON array of 1–500 leads.");
                    return api("/leads/import", { leads });
                  }, "Leads imported paused. Consent is recorded separately.");
                }}
              >
                <label className="outreach-field">
                  Lead JSON
                  <textarea
                    name="import"
                    rows={5}
                    required
                    placeholder={
                      '[{"email":"person@example.com","company":"Studio","timezone":"Asia/Bangkok"}]'
                    }
                  />
                </label>
                <button disabled={busy}>Import leads</button>
              </form>
            </details>
          </div>
          <div className="outreach-panel">
            <h2>
              Prospect ledger <Badge>{leads.length} loaded</Badge>
            </h2>
            {!loading && !leads.length && (
              <p>No leads yet. Import a permissioned prospect to begin.</p>
            )}
            <div className="outreach-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Prospect</th>
                    <th>Score</th>
                    <th>Status</th>
                    <th>Sequence</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {leads.map((l) => (
                    <tr key={l.id}>
                      <td>
                        <strong>
                          {l.company || l.name || "Unnamed prospect"}
                        </strong>
                        <br />
                        {l.email || "No email"}
                      </td>
                      <td>{l.score}</td>
                      <td>{l.status}</td>
                      <td>{l.sequence_paused ? "Paused" : "Running"}</td>
                      <td>
                        <button onClick={() => setSelected(l.id)}>Open</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
      {view === "outreach" && (
        <div className="outreach-grid">
          <div className="outreach-panel">
            <h2>Conversation</h2>
            {leadSelect()}
            {current && (
              <>
                <p>
                  <Badge>
                    {current.sequence_paused ? "Paused" : "Running"}
                  </Badge>{" "}
                  {current.email}
                </p>
                <div className="outreach-actions">
                  <button
                    disabled={busy}
                    onClick={() =>
                      void act(
                        () =>
                          api(
                            `/leads/${selected}/${current.sequence_paused ? "resume" : "pause"}`,
                            {},
                          ),
                        current.sequence_paused
                          ? "Sequence resumed."
                          : "Sequence paused.",
                      )
                    }
                  >
                    {current.sequence_paused
                      ? "Resume sequence"
                      : "Pause sequence"}
                  </button>
                  <button
                    disabled={busy}
                    onClick={() =>
                      void act(
                        () => api(`/leads/${selected}/qualify`, {}),
                        "Lead qualified.",
                      )
                    }
                  >
                    Qualify lead
                  </button>
                </div>
              </>
            )}
            {visibleMessages.map((m) => (
              <article className="outreach-message" key={m.id}>
                <div>
                  <Badge>{m.direction === "in" ? "Reply" : m.status}</Badge>{" "}
                  {m.scheduled_at && new Date(m.scheduled_at).toLocaleString()}
                </div>
                <strong>{m.payload?.subject}</strong>
                <p>
                  {m.payload?.text ||
                    "Body unavailable or retention period ended."}
                </p>
                {m.failure_reason && <p>{m.failure_reason}</p>}
                {["draft", "review", "pending_approval", "deferred"].includes(
                  m.status,
                ) && (
                  <button
                    disabled={busy}
                    onClick={() =>
                      void act(
                        () => api(`/messages/${m.id}/approve`, {}),
                        "Message approved. Send-time policy checks still apply.",
                      )
                    }
                  >
                    Approve message
                  </button>
                )}
              </article>
            ))}
            {selected &&
              conversationLead === selected &&
              !visibleMessages.length && (
                <p>No messages yet. Draft the first permissioned contact.</p>
              )}
          </div>
          <div>
            <form
              className="outreach-panel"
              onSubmit={(e) => {
                const d = values(e);
                void act(
                  () =>
                    api("/messages", {
                      lead_id: selected,
                      contact_id: str(d, "contact"),
                      connection_id: str(d, "connection"),
                      campaign_id: str(d, "campaign") || null,
                      subject: str(d, "subject"),
                      text: str(d, "text"),
                      language: str(d, "language"),
                    }),
                  "Draft saved for review. Nothing sent.",
                );
              }}
            >
              <h2>Draft message</h2>
              <label className="outreach-field">
                Contact
                <select name="contact" required>
                  <option value="">Choose permissioned contact</option>
                  {visibleContacts
                    .filter((c) => c.consent)
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.channel}: {c.address}
                      </option>
                    ))}
                </select>
              </label>
              <label className="outreach-field">
                Connection
                <select name="connection" required>
                  <option value="">Choose account</option>
                  {connections.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.provider}: {c.account_id}{" "}
                      {c.enabled ? "" : "(disabled)"}
                    </option>
                  ))}
                </select>
              </label>
              <label className="outreach-field">
                Campaign
                <select name="campaign">
                  <option value="">One message only</option>
                  {campaigns.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="outreach-field">
                Language
                <select name="language">
                  <option value="en">English</option>
                  <option value="th">ไทย</option>
                  <option value="id">Bahasa Indonesia</option>
                </select>
              </label>
              <Field name="subject" label="Subject" />
              <label className="outreach-field">
                Message
                <textarea
                  name="text"
                  required
                  rows={5}
                  placeholder="Introduce yourself, explain relevance, and include opt-out instructions."
                />
              </label>
              <button disabled={busy || !selected}>Save draft</button>
              <label className="outreach-check">
                <input type="checkbox" name="use_ai" /> Use AI rewrite if
                enabled (sends name, company and offer to Anthropic)
              </label>
              <button
                type="button"
                disabled={busy || !selected}
                onClick={(e) => {
                  const d = new FormData(e.currentTarget.form!);
                  void act(async () => {
                    if (
                      !str(d, "contact") ||
                      !str(d, "connection") ||
                      !str(d, "campaign")
                    )
                      throw new Error(
                        "Choose a contact, connection and campaign to generate a draft.",
                      );
                    return api("/messages/generate", {
                      lead_id: selected,
                      contact_id: str(d, "contact"),
                      connection_id: str(d, "connection"),
                      campaign_id: str(d, "campaign"),
                      step: 0,
                      use_ai: d.get("use_ai") === "on",
                    });
                  }, "Campaign draft generated for review. Nothing sent.");
                }}
              >
                Generate campaign draft
              </button>
            </form>
            <form
              className="outreach-panel"
              onSubmit={(e) => {
                const d = values(e);
                void act(
                  () =>
                    api("/campaigns", {
                      name: str(d, "name"),
                      sender: str(d, "sender"),
                      offer: str(d, "offer"),
                      language: str(d, "language"),
                    }),
                  "Campaign created disabled.",
                );
              }}
            >
              <h2>Sequence settings</h2>
              <p>Days 0 → 3 → 7 → 14 → 30. Email by default.</p>
              <Field label="Campaign name" name="name" required />
              <Field label="Sender name" name="sender" required />
              <Field label="Offer" name="offer" required />
              <label className="outreach-field">
                Template language
                <select name="language">
                  <option value="en">English</option>
                  <option value="th">ไทย</option>
                  <option value="id">Bahasa Indonesia</option>
                </select>
              </label>
              <button disabled={busy}>Create campaign</button>
              {campaigns.map((c) => (
                <div className="outreach-row" key={c.id}>
                  <span>{c.name}</span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void act(
                        () =>
                          api(
                            `/campaigns/${c.id}`,
                            { enabled: !c.enabled },
                            "PATCH",
                          ),
                        "Campaign updated.",
                      )
                    }
                  >
                    {c.enabled ? "Disable" : "Enable"}
                  </button>
                </div>
              ))}
            </form>
          </div>
        </div>
      )}
      {view === "pipeline" && (
        <>
          <form
            className="outreach-panel outreach-inline"
            onSubmit={(e) => {
              const d = values(e);
              const amount = str(d, "amount");
              void act(
                () =>
                  api("/deals", {
                    lead_id: selected,
                    title: str(d, "title"),
                    amount_cents: amount
                      ? Math.round(Number(amount) * 100)
                      : null,
                    currency: str(d, "currency"),
                    checkout_url: str(d, "url") || null,
                  }),
                "Deal created. Share your merchant link when ready.",
              );
            }}
          >
            <h2>Create deal</h2>
            {leadSelect()}
            <Field label="Deal title" name="title" required />
            <Field
              label="Amount"
              name="amount"
              type="number"
              min={0}
              step="0.01"
            />
            <Field
              label="Currency"
              name="currency"
              defaultValue="THB"
              required
              maxLength={3}
            />
            <Field
              label="Merchant checkout URL"
              name="url"
              type="url"
              placeholder="https://"
            />
            <button disabled={busy || !selected}>Create deal</button>
          </form>
          <div className="outreach-pipeline">
            {(["open", "won", "lost"] as const).map((stage) => (
              <div className="outreach-panel" key={stage}>
                <h2>
                  {stage}{" "}
                  <Badge>
                    {deals.filter((d) => d.status === stage).length}
                  </Badge>
                </h2>
                {deals
                  .filter((d) => d.status === stage)
                  .map((d) => (
                    <article className="outreach-message" key={d.id}>
                      <h3>{d.title}</h3>
                      <p>
                        {d.amount_cents == null
                          ? "Not priced"
                          : new Intl.NumberFormat(undefined, {
                              style: "currency",
                              currency: d.currency,
                            }).format(d.amount_cents / 100)}
                      </p>
                      {safeExternalUrl(d.checkout_url) && (
                        <a
                          href={safeExternalUrl(d.checkout_url)}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          Open merchant checkout ↗
                        </a>
                      )}
                      <div className="outreach-actions">
                        {(["open", "won", "lost"] as const)
                          .filter((s) => s !== stage)
                          .map((s) => (
                            <button
                              key={s}
                              disabled={busy}
                              onClick={() =>
                                void act(
                                  () =>
                                    api(
                                      `/deals/${d.id}`,
                                      { status: s },
                                      "PATCH",
                                    ),
                                  `Deal marked ${s}.`,
                                )
                              }
                            >
                              Mark {s}
                            </button>
                          ))}
                      </div>
                    </article>
                  ))}
              </div>
            ))}
          </div>
        </>
      )}
      {view === "integrations" && (
        <>
          <div className="outreach-grid">
            <div className="outreach-panel">
              <h2>Active Outreach</h2>
              <p className="outreach-price">THB 2,000 / month</p>
              <Badge>
                {billing?.entitled
                  ? "Subscription active"
                  : "Subscription required"}
              </Badge>
              <p>
                {caps?.outreach_enabled
                  ? "Server outreach enabled; account and recipient checks still apply."
                  : "Sending disabled by server configuration"}
              </p>
              <button
                disabled={busy || !!billing?.entitled}
                onClick={() =>
                  void act(async () => {
                    const result = await api<{ url: string }>(
                      "/billing/checkout",
                      {
                        success_url:
                          window.location.origin + "/dashboard/integrations",
                        cancel_url:
                          window.location.origin + "/dashboard/integrations",
                      },
                    );
                    const url = safeExternalUrl(result.url);
                    if (!url)
                      throw new Error("Checkout returned an invalid URL.");
                    window.location.assign(url);
                  }, "Opening secure checkout…")
                }
              >
                Subscribe with Stripe
              </button>
              <p className="outreach-help">
                Billing requires tenant admin access and HTTPS return URLs.
                Merchant deal payments remain separate.
              </p>
            </div>
            <form
              className="outreach-panel"
              onSubmit={(e) => {
                const form = e.currentTarget,
                  d = values(e);
                void act(async () => {
                  await api("/connections", {
                    provider: str(d, "provider"),
                    account_id: str(d, "account"),
                    credentials: {
                      access_token: str(d, "token"),
                      account_id: str(d, "account"),
                      from_email: str(d, "from"),
                      webhook_secret: str(d, "webhookSecret"),
                      webhook_verify_token: str(d, "verifyToken"),
                    },
                    settings: {
                      ...(str(d, "reply")
                        ? { reply_alias: str(d, "reply") }
                        : {}),
                    },
                  });
                  form.reset();
                }, "Connection saved disabled. Verify provider access before enabling.");
              }}
            >
              <h2>Connect account</h2>
              <label className="outreach-field">
                Provider
                <select name="provider">
                  {[...channels, ...publishers].map((c) => (
                    <option key={c}>{c}</option>
                  ))}
                </select>
              </label>
              <Field name="account" label="Account ID" required />
              <Field
                name="token"
                label="Access token"
                type="password"
                autoComplete="new-password"
                required
              />
              <Field name="from" label="Verified sender email" type="email" />
              <Field name="reply" label="Inbound reply alias" type="email" />
              <Field
                name="webhookSecret"
                label="Webhook signing secret"
                type="password"
                autoComplete="new-password"
              />
              <Field
                name="verifyToken"
                label="Webhook verification token (Meta)"
                type="password"
                autoComplete="new-password"
              />
              <button disabled={busy}>Save connection</button>
            </form>
          </div>
          <div className="outreach-panel">
            <h2>Account readiness</h2>
            {!connections.length && (
              <p>
                No connected accounts. Add one above; saving does not enable
                sends.
              </p>
            )}
            {connections.map((c) => (
              <form
                className="outreach-row"
                key={c.id}
                onSubmit={(e) => {
                  const d = values(e);
                  void act(
                    () =>
                      api(`/connections/${c.id}/verify`, {
                        evidence: str(d, "evidence"),
                        enabled: d.get("enabled") === "on",
                      }),
                    "Connection verification recorded.",
                  );
                }}
              >
                <div>
                  <strong>{c.provider}</strong>
                  <p>{c.account_id}</p>
                  <Badge>{c.enabled ? "Enabled" : "Disabled"}</Badge>
                </div>
                <Field
                  label={`Verification evidence for ${c.account_id}`}
                  name="evidence"
                  required
                  placeholder="Provider approval / controlled test reference"
                />
                <label>
                  <input type="checkbox" name="enabled" /> Enable account
                </label>
                <button disabled={busy}>Record verification</button>
              </form>
            ))}
          </div>
          <div className="outreach-panel">
            <h2>Channel capabilities</h2>
            <div className="outreach-table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Channel</th>
                    <th>Messages</th>
                    <th>Publishing</th>
                    <th>Server gate</th>
                  </tr>
                </thead>
                <tbody>
                  {caps?.channels.map((c) => (
                    <tr key={c.channel}>
                      <td>{c.channel}</td>
                      <td>{c.messages ? "Supported" : "—"}</td>
                      <td>{c.publishing ? "Supported" : "—"}</td>
                      <td>
                        {c.enabled ? "Enabled" : "Disabled"}
                        {c.blocked_reasons?.length
                          ? ": " + c.blocked_reasons.join(", ")
                          : ""}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="outreach-help">
              Supported means an adapter exists, not that your account has
              provider approval.
            </p>
          </div>
        </>
      )}
    </section>
  );
}

function ContactForm({
  leadId,
  busy,
  act,
}: {
  leadId: string;
  busy: boolean;
  act: (action: () => Promise<unknown>, message: string) => Promise<void>;
}) {
  return (
    <form
      onSubmit={(e) => {
        const d = values(e);
        void act(
          () =>
            api("/contacts", {
              lead_id: leadId,
              channel: str(d, "channel"),
              address: str(d, "address"),
              consent: d.get("consent") === "on",
              consent_source: str(d, "source") || null,
            }),
          "Contact permission saved.",
        );
      }}
    >
      <label className="outreach-field">
        Channel
        <select name="channel">
          {channels.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
      </label>
      <Field label="Contact address" name="address" required />
      <Field
        label="Permission evidence"
        name="source"
        placeholder="Opt-in date and source"
      />
      <label className="outreach-check">
        <input type="checkbox" name="consent" /> This person agreed to contact
        on this channel
      </label>
      <button disabled={busy}>Save contact permission</button>
    </form>
  );
}
