/**
 * Buy page — public checkout flow. Renders the selected tier and a
 * form (tenant_id, channel, billing_cycle) that posts to
 * /api/sea/payments/checkout. The backend returns a Stripe Checkout
 * URL and we redirect the buyer there.
 */
"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { checkout, pricing, type Tier } from "@/lib/api";

function BuyPageInner() {
  const sp = useSearchParams();
  const tierParam = (sp.get("tier") || "diagnostic").toLowerCase();
  const allowedTiers = new Set(["diagnostic", "pilot", "retainer"]);
  const tier = allowedTiers.has(tierParam) ? tierParam : "diagnostic";

  const [tiers, setTiers] = useState<Tier[] | null>(null);
  const [channel, setChannel] = useState("shopify");
  const [tenantId, setTenantId] = useState("");
  const [billing, setBilling] = useState<"monthly" | "annual">("monthly");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    pricing.tiers().then((r) => setTiers(r.tiers)).catch(() => {});
  }, []);

  // When the buyer lands here from the dashboard sidebar (?tier=...),
  // pre-fill tenant_id from the logged-in user's tenant.
  useEffect(() => {
    if (typeof window === "undefined") return;
    const u = localStorage.getItem("current_user");
    if (!u) return;
    try {
      const obj = JSON.parse(u);
      if (obj?.tenant_id) setTenantId(String(obj.tenant_id));
    } catch {
      /* ignore */
    }
  }, []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!tenantId.trim()) {
      setError("tenant_id is required (any short id works)");
      return;
    }
    setBusy(true);
    try {
      // Stripe requires https:// on success_url/cancel_url. In dev (localhost
      // http) we use the explicitly-trusted https://localhost hosts that
      // Stripe's test-mode dashboard accepts. In production this is a real
      // https origin from NEXT_PUBLIC_SITE_URL (no special-casing needed).
      const origin =
        (typeof window !== "undefined" &&
          (process.env.NEXT_PUBLIC_SITE_URL ||
            window.location.origin.replace(/^http:/, "https:"))) ||
        "https://app.graxia.ai";
      const r = await checkout.create({
        tier: tier as CheckoutTier,
        tenant_id: tenantId.trim(),
        channel,
        success_url: `${origin}/success?session_id={CHECKOUT_SESSION_ID}`,
        cancel_url: `${origin}/buy?cancelled=1&tier=${tier}`,
        billing_cycle: billing,
      });
      // Redirect to Stripe Checkout
      window.location.href = r.url;
    } catch (err: any) {
      setError(err?.message || "Checkout failed");
      setBusy(false);
    }
  };

  const current = tiers?.find((t) => t.tier === tier) ?? null;

  return (
    <div className="mx-auto max-w-3xl space-y-8 px-6 py-12">
      <div>
        <Link href="/pricing" className="text-sm text-indigo-600 hover:text-indigo-700">
          ← Back to pricing
        </Link>
      </div>

      <div>
        <h1 className="text-3xl font-bold text-slate-900">Buy {tier}</h1>
        <p className="mt-2 text-sm text-slate-600">
          You'll be redirected to Stripe to enter payment details. After
          payment, your diagnostic is queued automatically and you'll be
          returned to the dashboard.
        </p>
      </div>

      {current && (
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-5">
          <div className="flex items-baseline justify-between">
            <div>
              <h2 className="text-lg font-semibold capitalize text-slate-900">
                {current.tier}
              </h2>
              <p className="mt-1 text-sm text-slate-600">{current.description}</p>
            </div>
            <div className="text-right">
              <div className="text-2xl font-bold text-slate-900">
                ฿{billing === "monthly" ? current.monthly_thb : current.annual_thb}
              </div>
              <p className="text-xs text-slate-500">
                {billing === "monthly" ? "per month" : "per year (17% off)"}
              </p>
            </div>
          </div>
        </div>
      )}

      <form
        onSubmit={submit}
        className="space-y-5 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        {/* Channel */}
        <div>
          <label className="block text-sm font-medium text-slate-700">Channel</label>
          <p className="mt-1 text-xs text-slate-500">
            Which e-commerce channel is this purchase for? (drives the
            proof-to-profit report's data import)
          </p>
          <select
            value={channel}
            onChange={(e) => setChannel(e.target.value)}
            className="mt-2 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-200"
          >
            <option value="shopify">Shopify</option>
            <option value="tiktok">TikTok Shop</option>
            <option value="lazada">Lazada</option>
            <option value="shopee">Shopee</option>
            <option value="amazon">Amazon</option>
            <option value="other">Other</option>
          </select>
        </div>

        {/* Tenant id */}
        <div>
          <label className="block text-sm font-medium text-slate-700">
            Tenant ID
          </label>
          <p className="mt-1 text-xs text-slate-500">
            Any short identifier for this engagement (e.g.{" "}
            <code className="rounded bg-slate-100 px-1">acme-2026-q3</code>).
            Carries through to the webhook so we know where to credit
            the diagnostic.
          </p>
          <input
            value={tenantId}
            onChange={(e) => setTenantId(e.target.value)}
            placeholder="acme-2026-q3"
            required
            className="mt-2 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-200"
          />
        </div>

        {/* Billing cycle */}
        <div>
          <label className="block text-sm font-medium text-slate-700">
            Billing cycle
          </label>
          <div className="mt-2 grid grid-cols-2 gap-2">
            {(["monthly", "annual"] as const).map((b) => (
              <button
                key={b}
                type="button"
                onClick={() => setBilling(b)}
                className={`rounded-lg border px-3 py-2 text-sm font-medium capitalize transition ${
                  billing === b
                    ? "border-emerald-500 bg-emerald-50 text-emerald-800"
                    : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                }`}
              >
                {b}
                {b === "annual" && (
                  <span className="ml-2 text-xs text-emerald-600">17% off</span>
                )}
              </button>
            ))}
          </div>
        </div>

        {error && (
          <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
            {error}
          </div>
        )}

        <button
          type="submit"
          disabled={busy || !tiers}
          className="w-full rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
        >
          {busy ? "Redirecting to Stripe..." : `Pay ฿${current ? (billing === "monthly" ? current.monthly_thb : current.annual_thb) : "..."} now`}
        </button>

        <p className="text-center text-xs text-slate-400">
          Secured by Stripe. Card or PromptPay supported.
        </p>
      </form>
    </div>
  );
}

type CheckoutTier = "diagnostic" | "pilot" | "retainer";

export default function BuyPage() {
  return (
    <Suspense
      fallback={
        <div className="px-6 py-12 text-center text-sm text-slate-400">
          Loading…
        </div>
      }
    >
      <BuyPageInner />
    </Suspense>
  );
}
