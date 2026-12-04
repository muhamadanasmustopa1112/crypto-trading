import { useMemo, useState } from "react";
import { FlaskConical, Play } from "lucide-react";
import type { BacktestResult } from "../types";

interface BacktestPanelProps {
  pairs: string[];
  defaultSymbol: string;
  defaultCapital: number;
}

function fmtUsd(n: number): string {
  return `$${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function fmtSignedUsd(n: number): string {
  const sign = n >= 0 ? "+" : "-";
  return `${sign}$${Math.abs(n).toFixed(2)}`;
}

function fmtDateShort(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("id-ID", { day: "2-digit", month: "short", year: "2-digit" });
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

export function BacktestPanel({ pairs, defaultSymbol, defaultCapital }: BacktestPanelProps) {
  const [symbol, setSymbol] = useState<string>(defaultSymbol || "BTC/USDT");
  const [timeframe, setTimeframe] = useState<string>("1h");
  const [days, setDays] = useState<number>(90);
  const [riskPct, setRiskPct] = useState<string>("1.5");
  const [feePct, setFeePct] = useState<string>("0.05");
  const [allowShort, setAllowShort] = useState<boolean>(true);
  const [leverage, setLeverage] = useState<string>("2");
  const [dynamicRisk, setDynamicRisk] = useState<boolean>(true);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<BacktestResult | null>(null);

  const pairOptions = useMemo(() => {
    const base = new Set([...pairs, "BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT"]);
    return Array.from(base);
  }, [pairs]);

  async function handleRun() {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch("/api/backtest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          symbol,
          timeframe,
          days,
          initial_capital_usdt: defaultCapital || 62.5,
          risk_pct: parseFloat(riskPct) || 1.0,
          fee_pct: parseFloat(feePct) || 0.1,
          allow_short: allowShort,
          leverage: allowShort ? Math.max(1, Math.min(5, parseFloat(leverage) || 1)) : 1,
          dynamic_risk: dynamicRisk,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Backtest gagal (${res.status})`);
      }
      setResult(data as BacktestResult);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Gagal menjalankan backtest");
    } finally {
      setLoading(false);
    }
  }

  const curveGeometry = useMemo(() => {
    if (!result || result.equity_curve.length < 2) return null;
    const pts = result.equity_curve;
    const width = 760;
    const height = 210;
    const padL = 12;
    const padR = 58;
    const padT = 14;
    const padB = 22;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;

    let min = Infinity;
    let max = -Infinity;
    for (const p of pts) {
      min = Math.min(min, p.equity, p.buy_hold_equity);
      max = Math.max(max, p.equity, p.buy_hold_equity);
    }
    const pad = (max - min) * 0.1 || 1;
    min -= pad;
    max += pad;

    const xOf = (i: number) => padL + (i / (pts.length - 1)) * plotW;
    const yOf = (v: number) => padT + plotH - ((v - min) / (max - min || 1)) * plotH;

    const stratPath = pts.map((p, i) => `${i === 0 ? "M" : "L"} ${xOf(i).toFixed(1)} ${yOf(p.equity).toFixed(1)}`).join(" ");
    const bhPath = pts.map((p, i) => `${i === 0 ? "M" : "L"} ${xOf(i).toFixed(1)} ${yOf(p.buy_hold_equity).toFixed(1)}`).join(" ");
    const ticks = [0, 0.5, 1].map((t) => min + t * (max - min));

    return {
      width,
      height,
      padL,
      padR,
      padT,
      padB,
      stratPath,
      bhPath,
      ticks,
      yOf,
      startLabel: fmtDateShort(pts[0].time),
      endLabel: fmtDateShort(pts[pts.length - 1].time),
    };
  }, [result]);

  const verdictStyle =
    result?.verdict.status === "CONSTRUCTIVE" || result?.verdict.status === "DEFENSIVE_CASH"
      ? "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-200"
      : result?.verdict.status === "NEGATIVE"
      ? "border-rose-300 bg-rose-50 text-rose-800 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-200"
      : "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200";

  return (
    <div className="space-y-4">
      {/* Controls Bar */}
      <div className="grid grid-cols-2 gap-3 rounded-md border border-slate-200 bg-slate-50 p-3 text-xs sm:grid-cols-6 dark:border-slate-800 dark:bg-[#070B14]">
        <div>
          <label className="mb-1 block text-[11px] font-medium text-slate-500 dark:text-slate-400">Pair</label>
          <select
            value={symbol}
            onChange={(e) => setSymbol(e.target.value)}
            className="w-full cursor-pointer rounded border border-slate-300 bg-white px-2 py-1.5 font-mono dark:border-slate-700 dark:bg-[#0E1223]"
          >
            {pairOptions.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-slate-500 dark:text-slate-400">Timeframe</label>
          <select
            value={timeframe}
            onChange={(e) => setTimeframe(e.target.value)}
            className="w-full cursor-pointer rounded border border-slate-300 bg-white px-2 py-1.5 font-mono dark:border-slate-700 dark:bg-[#0E1223]"
          >
            {["15m", "1h", "4h", "1d"].map((tf) => (
              <option key={tf} value={tf}>
                {tf}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-slate-500 dark:text-slate-400">Periode</label>
          <select
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            className="w-full cursor-pointer rounded border border-slate-300 bg-white px-2 py-1.5 font-mono dark:border-slate-700 dark:bg-[#0E1223]"
          >
            {[30, 60, 90, 180, 365].map((d) => (
              <option key={d} value={d}>
                {d} hari
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-slate-500 dark:text-slate-400">Risk / Trade (%)</label>
          <input
            type="number"
            step="0.25"
            min="0.1"
            max="10"
            value={riskPct}
            onChange={(e) => setRiskPct(e.target.value)}
            className="w-full rounded border border-slate-300 bg-white px-2 py-1.5 font-mono dark:border-slate-700 dark:bg-[#0E1223]"
          />
        </div>

        <div>
          <label className="mb-1 block text-[11px] font-medium text-slate-500 dark:text-slate-400">
            Spot Fee (%) <span className="font-mono text-[10px] text-slate-400">0.1 = Binance</span>
          </label>
          <input
            type="number"
            step="0.05"
            min="0"
            max="1"
            value={feePct}
            onChange={(e) => setFeePct(e.target.value)}
            className="w-full rounded border border-slate-300 bg-white px-2 py-1.5 font-mono dark:border-slate-700 dark:bg-[#0E1223]"
          />
        </div>

        <div className="flex items-end">
          <button
            type="button"
            disabled={loading}
            onClick={handleRun}
            className="inline-flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-emerald-700 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {loading ? "Menguji..." : "Jalankan Backtest"}
          </button>
        </div>

        <div className="col-span-2 flex flex-wrap items-center gap-4 border-t border-slate-200 pt-2.5 sm:col-span-6 dark:border-slate-800">
          <label className="flex cursor-pointer items-center gap-1.5 font-medium text-slate-700 dark:text-slate-200">
            <input
              type="checkbox"
              checked={allowShort}
              onChange={(e) => setAllowShort(e.target.checked)}
              className="rounded border-slate-300"
            />
            <span>Mode Futures 2-Arah (LONG + SHORT)</span>
          </label>
          {allowShort && (
            <label className="flex items-center gap-1.5 text-slate-600 dark:text-slate-300">
              <span>Leverage Isolated:</span>
              <select
                value={leverage}
                onChange={(e) => setLeverage(e.target.value)}
                className="cursor-pointer rounded border border-slate-300 bg-white px-2 py-0.5 font-mono dark:border-slate-700 dark:bg-[#0E1223]"
              >
                {["1", "2", "3", "5"].map((lv) => (
                  <option key={lv} value={lv}>
                    {lv}x
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="flex cursor-pointer items-center gap-1.5 text-slate-600 dark:text-slate-300">
            <input
              type="checkbox"
              checked={dynamicRisk}
              onChange={(e) => setDynamicRisk(e.target.checked)}
              className="rounded border-slate-300"
            />
            <span>Dynamic Risk (Grade A+ 1.35x / A 1.0x / B 0.75x)</span>
          </label>
        </div>
      </div>

      {error && (
        <div className="rounded-md border border-rose-300 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-200">
          {error}
        </div>
      )}

      {!result && !loading && (
        <div className="flex flex-col items-center justify-center rounded-md border border-dashed border-slate-300 py-10 text-center dark:border-slate-800">
          <FlaskConical className="mb-2 h-6 w-6 text-slate-400" />
          <p className="text-xs font-medium text-slate-600 dark:text-slate-300">
            Uji Strategi v2: Filter Tren EMA200 + EMA20/50 + RSI14 + Volume + Breakeven (+1R) &amp; Trailing Stop (+1.6R)
          </p>
          <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
            Gunakan Spot Fee 0.1% (standar Binance). Filter EMA200 menahan entry saat pasar downtrend untuk melindungi modal.
          </p>
        </div>
      )}

      {result && (
        <div className="space-y-4">
          {/* Verdict Banner */}
          <div className={`rounded-md border px-3.5 py-2.5 text-xs ${verdictStyle}`}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-mono font-semibold">{result.verdict.status}</span>
              <span className="font-mono text-[11px] opacity-80">
                {result.symbol} · {result.timeframe} · {result.candles_analyzed} candle ({fmtDateShort(result.period_start)} –{" "}
                {fmtDateShort(result.period_end)})
              </span>
            </div>
            <p className="mt-1 leading-relaxed">{result.verdict.summary}</p>
          </div>

          {/* KPI Grid */}
          <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-3 lg:grid-cols-6">
            <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-[#070B14]">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">Final Equity</div>
              <div className="mt-1 font-mono text-sm font-bold tabular-nums">{fmtUsd(result.final_equity_usdt)}</div>
              <div
                className={`font-mono text-[11px] font-semibold tabular-nums ${
                  result.total_return_pct >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"
                }`}
              >
                {result.total_return_pct >= 0 ? "+" : ""}
                {result.total_return_pct}%
              </div>
            </div>

            <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-[#070B14]">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">Buy &amp; Hold</div>
              <div
                className={`mt-1 font-mono text-sm font-bold tabular-nums ${
                  result.buy_and_hold_return_pct >= 0
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-rose-600 dark:text-rose-400"
                }`}
              >
                {result.buy_and_hold_return_pct >= 0 ? "+" : ""}
                {result.buy_and_hold_return_pct}%
              </div>
              <div className="font-mono text-[11px] text-slate-400">Benchmark</div>
            </div>

            <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-[#070B14]">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">Win Rate</div>
              <div className="mt-1 font-mono text-sm font-bold tabular-nums">{result.win_rate_pct}%</div>
              <div className="font-mono text-[11px] text-slate-400">
                {result.wins}W / {result.losses}L ({result.total_trades})
              </div>
            </div>

            <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-[#070B14]">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">Profit Factor</div>
              <div className="mt-1 font-mono text-sm font-bold tabular-nums">{result.profit_factor}</div>
              <div className="font-mono text-[11px] text-slate-400">Avg {result.expectancy_r}R</div>
            </div>

            <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-[#070B14]">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">Max Drawdown</div>
              <div className="mt-1 font-mono text-sm font-bold text-rose-600 tabular-nums dark:text-rose-400">
                -{result.max_drawdown_pct}%
              </div>
              <div className="font-mono text-[11px] text-slate-400">Peak-to-trough</div>
            </div>

            <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-[#070B14]">
              <div className="text-[11px] text-slate-500 dark:text-slate-400">Total Fee</div>
              <div className="mt-1 font-mono text-sm font-bold tabular-nums">{fmtUsd(result.total_fees_usdt)}</div>
              <div className="font-mono text-[11px] text-slate-400">{result.fee_pct}% / sisi</div>
            </div>
          </div>

          {/* Equity Curve Chart */}
          {curveGeometry && (
            <div className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-[#070B14]">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                <span className="font-semibold text-slate-700 dark:text-slate-200">
                  Kurva Equity: Strategi vs Buy &amp; Hold
                </span>
                <div className="flex items-center gap-3 font-mono">
                  <span className="flex items-center gap-1.5 text-emerald-500">
                    <span className="inline-block h-2 w-2 rounded-full bg-emerald-500" />
                    Strategi Bot
                  </span>
                  <span className="flex items-center gap-1.5 text-slate-400">
                    <span className="inline-block h-2 w-2 rounded-full bg-slate-400" />
                    Buy &amp; Hold
                  </span>
                </div>
              </div>

              <svg viewBox={`0 0 ${curveGeometry.width} ${curveGeometry.height}`} className="h-52 w-full">
                {curveGeometry.ticks.map((tick, idx) => {
                  const y = curveGeometry.yOf(tick);
                  return (
                    <g key={idx}>
                      <line
                        x1={curveGeometry.padL}
                        y1={y}
                        x2={curveGeometry.width - curveGeometry.padR}
                        y2={y}
                        stroke="currentColor"
                        className="text-slate-200 dark:text-slate-800"
                        strokeDasharray="2 3"
                      />
                      <text
                        x={curveGeometry.width - curveGeometry.padR + 6}
                        y={y + 3}
                        className="fill-slate-400 font-mono text-[10px]"
                      >
                        ${tick.toFixed(1)}
                      </text>
                    </g>
                  );
                })}

                <path
                  d={curveGeometry.bhPath}
                  fill="none"
                  stroke="#94A3B8"
                  strokeWidth={1.3}
                  strokeDasharray="4 3"
                />
                <path d={curveGeometry.stratPath} fill="none" stroke="#22C55E" strokeWidth={1.8} />

                <text x={curveGeometry.padL} y={curveGeometry.height - 6} className="fill-slate-400 font-mono text-[10px]">
                  {curveGeometry.startLabel}
                </text>
                <text
                  x={curveGeometry.width - curveGeometry.padR}
                  y={curveGeometry.height - 6}
                  textAnchor="end"
                  className="fill-slate-400 font-mono text-[10px]"
                >
                  {curveGeometry.endLabel}
                </text>
              </svg>
            </div>
          )}

          {/* Simulated Trades Table */}
          <div className="overflow-x-auto">
            {result.trades.length === 0 ? (
              <p className="py-4 text-center text-xs text-slate-500">Tidak ada sinyal entry pada periode ini.</p>
            ) : (
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-500 dark:border-slate-800 dark:text-slate-400">
                    <th className="pb-2 font-medium">Arah</th>
                    <th className="pb-2 font-medium">Entry</th>
                    <th className="pb-2 font-medium">Exit</th>
                    <th className="pb-2 font-medium">Harga (Entry → Exit)</th>
                    <th className="pb-2 font-medium">Alasan</th>
                    <th className="pb-2 font-medium">Net PnL</th>
                    <th className="pb-2 font-medium">Fee</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                  {result.trades.slice(0, 40).map((t, idx) => (
                    <tr key={`${t.entry_time}-${idx}`}>
                      <td className="py-2 font-mono text-[11px] font-semibold">
                        <span
                          className={`rounded px-1.5 py-0.5 ${
                            t.side === "SELL"
                              ? "bg-rose-100 text-rose-700 dark:bg-rose-950 dark:text-rose-300"
                              : "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300"
                          }`}
                        >
                          {t.side === "SELL" ? "SHORT" : "LONG"} {t.grade ? `[${t.grade}]` : ""}
                        </span>
                      </td>
                      <td className="py-2 font-mono text-[11px] text-slate-500 dark:text-slate-400">{fmtTime(t.entry_time)}</td>
                      <td className="py-2 font-mono text-[11px] text-slate-500 dark:text-slate-400">{fmtTime(t.exit_time)}</td>
                      <td className="py-2 font-mono tabular-nums">
                        {fmtUsd(t.entry_price)} → {fmtUsd(t.exit_price)}
                      </td>
                      <td className="py-2 font-mono text-[11px]">{t.exit_reason}</td>
                      <td
                        className={`py-2 font-mono font-semibold tabular-nums ${
                          t.pnl_usdt >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"
                        }`}
                      >
                        {fmtSignedUsd(t.pnl_usdt)} ({t.r_multiple >= 0 ? "+" : ""}
                        {t.r_multiple}R)
                      </td>
                      <td className="py-2 font-mono text-[11px] text-slate-400">{fmtUsd(t.fee_usdt)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
