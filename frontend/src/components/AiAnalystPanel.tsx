import { ExternalLink, Newspaper, RefreshCw, Settings, ShieldAlert, ShieldCheck } from "lucide-react";
import type { LlmAnalysisData, LlmVetoInfo } from "../types";

interface AiAnalystPanelProps {
  analysis: LlmAnalysisData | null;
  veto: LlmVetoInfo | undefined;
  busy: boolean;
  onRunAnalysis: () => void;
  onOpenLlmSettings: () => void;
  onSelectPair: (symbol: string) => void;
}

function fmtTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("id-ID", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function AiAnalystPanel({
  analysis,
  veto,
  busy,
  onRunAnalysis,
  onOpenLlmSettings,
  onSelectPair,
}: AiAnalystPanelProps) {
  const biasBadge =
    analysis?.market_bias === "BULLISH"
      ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
      : analysis?.market_bias === "BEARISH"
      ? "border-rose-500/50 bg-rose-500/15 text-rose-600 dark:text-rose-300"
      : "border-amber-500/50 bg-amber-500/15 text-amber-600 dark:text-amber-300";

  const riskBadge =
    analysis?.event_risk === "HIGH"
      ? "border-rose-500/50 bg-rose-500/15 text-rose-600 dark:text-rose-300"
      : analysis?.event_risk === "MEDIUM"
      ? "border-amber-500/50 bg-amber-500/15 text-amber-600 dark:text-amber-300"
      : "border-emerald-500/50 bg-emerald-500/15 text-emerald-600 dark:text-emerald-300";

  return (
    <div className="space-y-4">
      {/* Top Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-slate-200 bg-slate-50 px-4 py-3 dark:border-slate-800 dark:bg-[#070B14]">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold text-slate-800 dark:text-slate-100">
              AI News &amp; Strategy Analyst + Risk Veto Gate
            </span>
            {veto && (
              <span
                className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[11px] font-semibold ${
                  veto.active
                    ? "border-rose-500/50 bg-rose-500/15 text-rose-600 dark:text-rose-300"
                    : "border-emerald-500/50 bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
                }`}
              >
                {veto.active ? <ShieldAlert className="h-3 w-3" /> : <ShieldCheck className="h-3 w-3" />}
                {veto.active ? "VETO ENTRY AKTIF" : "GATE: ALLOW"}
              </span>
            )}
          </div>
          <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
            Menggabungkan headline berita crypto live (CoinDesk, Cointelegraph, Decrypt) + Crypto Regime + Teknikal EMA200/RSI14.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onOpenLlmSettings}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-[#0E1223] dark:text-slate-200 dark:hover:bg-slate-800"
          >
            <Settings className="h-3.5 w-3.5" />
            Atur Provider LLM
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={onRunAnalysis}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-emerald-700 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
            {busy ? "Menganalisa Berita..." : "Jalankan Analisa AI"}
          </button>
        </div>
      </div>

      {!analysis ? (
        <div className="flex flex-col items-center justify-center rounded-md border border-dashed border-slate-300 py-10 text-center dark:border-slate-800">
          <Newspaper className="mb-2 h-6 w-6 text-slate-400" />
          <p className="text-xs font-medium text-slate-600 dark:text-slate-300">
            Belum ada analisa berita AI. Klik <strong>Jalankan Analisa AI</strong> untuk membaca berita pasar terbaru.
          </p>
          <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
            Default menggunakan 9Router Lokal (Antigravity OAuth). Bisa diganti ke Anthropic, OpenAI/Codex, DeepSeek, Qwen, atau MiMo di tombol <strong>Atur Provider LLM</strong>.
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          {/* Decision Strip */}
          <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
            <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-[#070B14]">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">Market Bias</div>
              <div className="mt-1.5">
                <span className={`rounded border px-2 py-0.5 font-mono text-xs font-bold ${biasBadge}`}>
                  {analysis.market_bias}
                </span>
              </div>
            </div>

            <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-[#070B14]">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">Event / News Risk</div>
              <div className="mt-1.5">
                <span className={`rounded border px-2 py-0.5 font-mono text-xs font-bold ${riskBadge}`}>
                  {analysis.event_risk}
                </span>
              </div>
            </div>

            <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-[#070B14]">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">Posture &amp; Confidence</div>
              <div className="mt-1 font-mono text-xs font-bold">
                {analysis.recommended_posture} ({analysis.confidence_pct}%)
              </div>
            </div>

            <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-[#070B14]">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">Model &amp; Waktu</div>
              <div className="mt-1 truncate font-mono text-[11px] font-semibold" title={`${analysis.provider}/${analysis.model}`}>
                {analysis.model}
              </div>
              <div className="font-mono text-[10px] text-slate-400">{fmtTime(analysis.created_at)}</div>
            </div>
          </div>

          {/* Executive Summary */}
          <div className="rounded-md border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-[#070B14]">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Briefing Eksekutif AI
            </h3>
            <p className="mt-2 text-xs leading-relaxed text-slate-700 dark:text-slate-200">
              {analysis.executive_summary}
            </p>
            {analysis.strategy_adjustments.length > 0 && (
              <ul className="mt-3 list-disc space-y-1 pl-4 text-xs text-slate-600 dark:text-slate-300">
                {analysis.strategy_adjustments.map((s, idx) => (
                  <li key={idx}>{s}</li>
                ))}
              </ul>
            )}
          </div>

          {/* Pair Recommendations + News Catalysts */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {/* Per-Pair Action */}
            <div className="rounded-md border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-[#070B14]">
              <h3 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Rekomendasi Per Koin
              </h3>
              {analysis.pair_recommendations.length === 0 ? (
                <p className="text-xs text-slate-400">Tidak ada rekomendasi spesifik per koin.</p>
              ) : (
                <div className="space-y-2">
                  {analysis.pair_recommendations.map((rec, idx) => (
                    <div
                      key={`${rec.symbol}-${idx}`}
                      onClick={() => onSelectPair(rec.symbol)}
                      className="cursor-pointer rounded border border-slate-200 bg-white p-2.5 text-xs transition-colors hover:border-slate-400 dark:border-slate-800 dark:bg-[#0E1223] dark:hover:border-slate-600"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-mono font-semibold">{rec.symbol}</span>
                        <span
                          className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-bold ${
                            rec.action === "BUY_PULLBACK"
                              ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
                              : rec.action === "AVOID"
                              ? "bg-rose-500/15 text-rose-600 dark:text-rose-300"
                              : "bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
                          }`}
                        >
                          {rec.action}
                        </span>
                      </div>
                      <p className="mt-1 text-[11px] text-slate-600 dark:text-slate-300">{rec.reason}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Key News Catalysts */}
            <div className="rounded-md border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-[#070B14]">
              <h3 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Katalis Berita Pasar
              </h3>
              <div className="space-y-2">
                {analysis.news_catalysts.map((cat, idx) => (
                  <div
                    key={idx}
                    className="rounded border border-slate-200 bg-white p-2.5 text-xs dark:border-slate-800 dark:bg-[#0E1223]"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="font-medium text-slate-800 dark:text-slate-100">{cat.headline}</span>
                      <span
                        className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[10px] font-bold ${
                          cat.impact === "BULLISH"
                            ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
                            : cat.impact === "BEARISH"
                            ? "bg-rose-500/15 text-rose-600 dark:text-rose-300"
                            : "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-300"
                        }`}
                      >
                        {cat.impact}
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">{cat.takeaway}</p>
                  </div>
                ))}
              </div>

              {analysis.headlines.length > 0 && (
                <div className="mt-3 border-t border-slate-200 pt-2.5 dark:border-slate-800">
                  <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Sumber Headline Live ({analysis.headlines.length})
                  </div>
                  <div className="max-h-36 space-y-1 overflow-y-auto text-[11px]">
                    {analysis.headlines.map((h, i) => (
                      <a
                        key={i}
                        href={h.link || "#"}
                        target="_blank"
                        rel="noreferrer"
                        className="flex items-center justify-between gap-2 rounded px-1.5 py-1 text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800/70"
                      >
                        <span className="truncate">
                          <strong className="font-mono text-[10px] text-slate-400">[{h.source}]</strong> {h.title}
                        </span>
                        <ExternalLink className="h-3 w-3 shrink-0 text-slate-400" />
                      </a>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
