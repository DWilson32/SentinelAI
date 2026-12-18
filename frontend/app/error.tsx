"use client";

import { RefreshCw, ServerCrash } from "lucide-react";

// Shown when a page cannot load its data. Without it, an unreachable API made
// the whole site a bare 500, as it did on 18 Dec 2026 when Render's free tier
// stopped waking sleeping services.
export default function ErrorPage({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-[#f4f7fb] px-5">
      <section className="max-w-lg rounded-lg border border-line bg-panel p-6 text-center shadow-soft">
        <ServerCrash className="mx-auto text-amber-600" size={32} aria-hidden="true" />
        <h1 className="mt-4 text-xl font-semibold text-ink">The data service is not responding</h1>
        <p className="mt-2 text-sm leading-6 text-muted">
          SentinelAI&rsquo;s API runs on a free server that sleeps when idle and can take up to a minute to wake.
          If it does not come back, the hosting provider may be having an outage. Nothing has been lost.
        </p>
        <button
          type="button"
          onClick={reset}
          className="mt-5 inline-flex min-h-10 items-center gap-2 rounded-md bg-sea px-4 text-sm font-semibold text-white hover:bg-cyan-700"
        >
          <RefreshCw size={16} aria-hidden="true" />
          Try again
        </button>
      </section>
    </main>
  );
}
