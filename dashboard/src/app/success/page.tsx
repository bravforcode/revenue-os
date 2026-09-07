/**
 * Success page — buyer lands here after Stripe Checkout completes.
 * Shows the session id and explains what happens next. Includes
 * a "Go to dashboard" button that returns to the authed admin
 * panel (login if needed).
 */
"use client";

import Link from "next/link";
import { Suspense } from "react";
import { useSearchParams } from "next/navigation";

function SuccessPageInner() {
  const sp = useSearchParams();
  const sessionId = sp.get("session_id") ?? "";

  return (
    <div className="mx-auto max-w-xl px-6 py-16 text-center">
      <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full bg-emerald-100">
        <svg
          className="h-8 w-8 text-emerald-600"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2.5}
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M4.5 12.75l6 6 9-13.5"
          />
        </svg>
      </div>

      <h1 className="mt-6 text-3xl font-bold tracking-tight text-slate-900">
        Payment received.
      </h1>
      <p className="mt-3 text-base text-slate-600">
        Your diagnostic is queued. You'll see a written report in your
        dashboard within 24 hours.
      </p>

      {sessionId && (
        <div className="mt-6 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-500">
          <p className="font-mono break-all">session: {sessionId}</p>
        </div>
      )}

      <div className="mt-8 flex flex-col items-center gap-3">
        <Link
          href="/"
          className="rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700"
        >
          Go to dashboard
        </Link>
        <Link
          href="/pricing"
          className="text-sm text-slate-500 hover:text-slate-700"
        >
          ← Back to pricing
        </Link>
      </div>

      <p className="mt-10 text-xs text-slate-400">
        A receipt has been emailed to you. Questions? Reply to the receipt
        or contact <a className="text-indigo-600 hover:underline" href="mailto:hello@graxia.ai">hello@graxia.ai</a>.
      </p>
    </div>
  );
}

export default function SuccessPage() {
  return (
    <Suspense
      fallback={
        <div className="px-6 py-12 text-center text-sm text-slate-400">
          Loading…
        </div>
      }
    >
      <SuccessPageInner />
    </Suspense>
  );
}
