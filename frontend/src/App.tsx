import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Moon,
  Pause,
  Play,
  RefreshCw,
  Send,
  Settings,
  ShieldAlert,
  Sun,
  X,
} from "lucide-react";
import { AiAnalystPanel } from "./components/AiAnalystPanel";
import { BacktestPanel } from "./components/BacktestPanel";
import { LlmSettingsSection } from "./components/LlmSettingsSection";
import { PriceChart } from "./components/PriceChart";
import type {
  BotLogRow,
  ChartResponse,
  LlmSettingsData,
  OverviewResponse,
  PositionRow,
  RuntimeSettings,
  ScannerItem,
} from "./types";

const COMPONENT_LABELS: Record<string, string> = {
  btc_trend: "BTC Trend Structure (25%)",
  alt_breadth: "Alt Breadth Participation (20%)",
  btc_dominance: "BTC Dominance Regime (15%)",
  funding_regime: "Perp Funding Regime (15%)",
  drawdown_volatility: "Drawdown & Volatility (15%)",
  momentum_thrust: "30D Momentum Thrust (10%)",
};

const POPULAR_PAIRS = [
  "BTC/USDT",
  "ETH/USDT",
  "SOL/USDT",
  "BNB/USDT",
  "XRP/USDT",
  "ADA/USDT",
  "DOGE/USDT",
  "AVAX/USDT",
  "LINK/USDT",
  "DOT/USDT",
  "SUI/USDT",
  "TON/USDT",
  "NEAR/USDT",
  "ARB/USDT",
  "OP/USDT",
  "PEPE/USDT",
];

function fmtUsd(n: number | null | undefined, digits = 2): string {
  if (n === null || n === undefined || Number.isNaN(n)) return "-";
  return `$${n.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}

function fmtSignedUsd(n: number | null | undefined): string {
  if (n === null || n === undefined || Number.isNaN(n)) return "-";
  const sign = n >= 0 ? "+" : "-";
  return `${sign}$${Math.abs(n).toFixed(2)}`;
}

function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("id-ID", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export default function App() {
  const [dark, setDark] = useState<boolean>(() => localStorage.getItem("theme") !== "light");
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [openPositions, setOpenPositions] = useState<PositionRow[]>([]);
  const [closedPositions, setClosedPositions] = useState<PositionRow[]>([]);
  const [logs, setLogs] = useState<BotLogRow[]>([]);
  const [scanner, setScanner] = useState<ScannerItem[]>([]);

  const [selectedSymbol, setSelectedSymbol] = useState<string>("BTC/USDT");
  const [chartTf, setChartTf] = useState<string>("15m");
  const [chartData, setChartData] = useState<ChartResponse | null>(null);

  // Interactive Trade Planner inputs
  const [planSl, setPlanSl] = useState<string>("");
  const [planTp, setPlanTp] = useState<string>("");
  const [planRiskPct, setPlanRiskPct] = useState<string>("1.0");

  // Settings modal
  const [showSettings, setShowSettings] = useState<boolean>(false);
  const [settingsTab, setSettingsTab] = useState<"bot" | "llm">("bot");
  const [rtForm, setRtForm] = useState<RuntimeSettings | null>(null);
  const [llmForm, setLlmForm] = useState<LlmSettingsData | null>(null);
  const [llmApiKeyInput, setLlmApiKeyInput] = useState<string>("");
  const [llmClearApiKey, setLlmClearApiKey] = useState<boolean>(false);

  const [activeTab, setActiveTab] = useState<"positions" | "scanner" | "ai" | "backtest" | "history" | "logs">("positions");
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    localStorage.setItem("theme", dark ? "dark" : "light");
  }, [dark]);

  const loadAll = useCallback(async () => {
    try {
      const [ovRes, posRes, logRes] = await Promise.all([
        fetch("/api/overview"),
        fetch("/api/positions"),
        fetch("/api/logs?limit=60"),
      ]);
      if (!ovRes.ok || !posRes.ok || !logRes.ok) {
        throw new Error("Backend API returned non-OK status");
      }
      const ov: OverviewResponse = await ovRes.json();
      const pos: { open: PositionRow[]; closed: PositionRow[] } = await posRes.json();
      const lg: { logs: BotLogRow[] } = await logRes.json();

      setOverview(ov);
      setOpenPositions(pos.open);
      setClosedPositions(pos.closed);
      setLogs(lg.logs);
    } catch (err) {
      setBanner({
        type: "err",
        text: err instanceof Error ? err.message : "Gagal terhubung ke backend FastAPI",
      });
    }
  }, []);

  const loadChart = useCallback(async (sym: string, tf: string) => {
    try {
      const res = await fetch(`/api/market/chart?symbol=${encodeURIComponent(sym)}&timeframe=${encodeURIComponent(tf)}&limit=240`);
      if (!res.ok) return;
      const data: ChartResponse = await res.json();
      setChartData(data);
      setPlanSl(String(data.suggested_sl));
      setPlanTp(String(data.suggested_tp));
    } catch {
      // silent chart retry on next poll
    }
  }, []);

  const loadScanner = useCallback(async () => {
    try {
      const res = await fetch("/api/scanner");
      if (!res.ok) return;
      const data = await res.json();
      setScanner(data.items || []);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    loadAll();
    loadScanner();
    const timer = setInterval(loadAll, 15000);
    return () => clearInterval(timer);
  }, [loadAll, loadScanner]);

  useEffect(() => {
    loadChart(selectedSymbol, chartTf);
  }, [selectedSymbol, chartTf, loadChart]);

  async function runAction(key: string, fn: () => Promise<string>) {
    setBusyAction(key);
    setBanner(null);
    try {
      const msg = await fn();
      setBanner({ type: "ok", text: msg });
      await Promise.all([loadAll(), loadChart(selectedSymbol, chartTf), loadScanner()]);
    } catch (err) {
      setBanner({ type: "err", text: err instanceof Error ? err.message : "Aksi gagal" });
    } finally {
      setBusyAction(null);
    }
  }

  async function postJson(url: string, body?: unknown) {
    const res = await fetch(url, {
      method: "POST",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || `Request failed (${res.status})`);
    }
    return data;
  }

  async function openSettingsModal(initialTab: "bot" | "llm" = "bot") {
    try {
      const [rtRes, llmRes] = await Promise.all([fetch("/api/settings"), fetch("/api/llm/settings")]);
      if (rtRes.ok && llmRes.ok) {
        const rtData: RuntimeSettings = await rtRes.json();
        const llmData: LlmSettingsData = await llmRes.json();
        setRtForm(rtData);
        setLlmForm(llmData);
        setLlmApiKeyInput("");
        setLlmClearApiKey(false);
        setSettingsTab(initialTab);
        setShowSettings(true);
      }
    } catch {
      setBanner({ type: "err", text: "Gagal memuat pengaturan" });
    }
  }

  // Live Position Sizer preview calculation
  const plannerPreview = useMemo(() => {
    const last = chartData?.candles[chartData.candles.length - 1]?.close ?? 0;
    const sl = parseFloat(planSl);
    const tp = parseFloat(planTp);
    const riskPct = parseFloat(planRiskPct);
    const equity = overview?.account.cash_equity_usdt ?? 62.5;
    const freeCash = overview?.account.free_cash_usdt ?? 62.5;

    if (!last || !sl || !tp || !riskPct || sl >= last || tp <= last || riskPct <= 0) {
      return { valid: false, qty: 0, notional: 0, riskUsd: 0, rr: 0 };
    }
    const riskUsdTarget = equity * (riskPct / 100);
    const riskPerUnit = last - sl;
    let qty = riskUsdTarget / riskPerUnit;
    let notional = qty * last;
    const maxNotional = freeCash * 0.95;
    if (notional > maxNotional && maxNotional > 0) {
      qty = maxNotional / last;
      notional = qty * last;
    }
    const actualRiskUsd = qty * riskPerUnit;
    const rr = (tp - last) / riskPerUnit;
    return {
      valid: freeCash >= 5,
      qty: Number(qty.toFixed(6)),
      notional: Number(notional.toFixed(2)),
      riskUsd: Number(actualRiskUsd.toFixed(2)),
      rr: Number(rr.toFixed(2)),
    };
  }, [chartData, planSl, planTp, planRiskPct, overview]);

  const applySlPercent = (pct: number) => {
    const last = chartData?.candles[chartData.candles.length - 1]?.close;
    if (!last) return;
    const newSl = Number((last * (1 - pct / 100)).toFixed(4));
    setPlanSl(String(newSl));
    const newTp = Number((last + 2.0 * (last - newSl)).toFixed(4));
    setPlanTp(String(newTp));
  };

  const applyRrTarget = (rr: number) => {
    const last = chartData?.candles[chartData.candles.length - 1]?.close;
    const sl = parseFloat(planSl);
    if (!last || !sl || sl >= last) return;
    const newTp = Number((last + rr * (last - sl)).toFixed(4));
    setPlanTp(String(newTp));
  };

  const regimeZone = overview?.regime?.zone ?? "NEUTRAL";
  const cbRec = overview?.circuit_breaker.recommendation ?? "TRADING_ALLOWED";

  const botAdviceText = useMemo(() => {
    const openCount = overview?.account.open_positions_count ?? 0;
    const autoTxt = overview?.auto_running ? "Auto-Bot AKTIF (cek tiap 60 dtk)" : "Auto-Bot PAUSED";
    if (cbRec !== "TRADING_ALLOWED") {
      return `${autoTxt} · Rem Risiko Aktif (${cbRec}): Entry baru diblokir sementara untuk lindungi modal. ${openCount} posisi aktif tetap dipantau SL/TP.`;
    }
    if (overview?.llm_veto?.active) {
      return `${autoTxt} · ${overview.llm_veto.reason}: Entry baru ditahan karena risiko berita. ${openCount} posisi aktif tetap dipantau SL/TP.`;
    }
    if (regimeZone === "RISK_OFF" && !overview?.ignore_regime_gate) {
      return `${autoTxt} · Pasar RISK_OFF (${overview?.regime?.score ?? 0}/100): Bot sengaja menahan entry otomatis agar tidak melawan tren turun. ${openCount} posisi aktif dipantau SL/TP.`;
    }
    if (regimeZone === "RISK_ON") {
      return `${autoTxt} · Pasar RISK_ON (${overview?.regime?.score ?? 0}/100): Kondisi mendukung tren naik; bot siap entry saat sinyal EMA+RSI terpenuhi. ${openCount} posisi aktif.`;
    }
    return `${autoTxt} · Pasar NEUTRAL (${overview?.regime?.score ?? 0}/100): Bot selektif mencari pullback sehat dengan ukuran posisi 75%. ${openCount} posisi aktif.`;
  }, [overview, cbRec, regimeZone]);

  const regimeColor =
    regimeZone === "RISK_ON"
      ? "text-emerald-700 bg-emerald-50 border-emerald-200 dark:text-emerald-300 dark:bg-emerald-950/50 dark:border-emerald-800"
      : regimeZone === "RISK_OFF"
      ? "text-rose-700 bg-rose-50 border-rose-200 dark:text-rose-300 dark:bg-rose-950/50 dark:border-rose-800"
      : "text-amber-700 bg-amber-50 border-amber-200 dark:text-amber-300 dark:bg-amber-950/50 dark:border-amber-800";

  const cbColor =
    cbRec === "TRADING_ALLOWED"
      ? "text-emerald-700 bg-emerald-50 border-emerald-200 dark:text-emerald-300 dark:bg-emerald-950/50 dark:border-emerald-800"
      : cbRec === "COOLDOWN"
      ? "text-amber-700 bg-amber-50 border-amber-200 dark:text-amber-300 dark:bg-amber-950/50 dark:border-amber-800"
      : "text-rose-700 bg-rose-50 border-rose-200 dark:text-rose-300 dark:bg-rose-950/50 dark:border-rose-800";

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 transition-colors dark:bg-[#020617] dark:text-slate-100">
      {/* Top Control Bar */}
      <header className="border-b border-slate-200 bg-white dark:border-slate-800/90 dark:bg-[#0B101E]">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-md border border-slate-300 bg-slate-100 font-mono text-sm font-bold text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100">
              CS
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-base font-semibold tracking-tight">Crypto Spot Desk</h1>
                <span className="rounded border border-slate-300 bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
                  DRY-RUN PAPER
                </span>
                <span
                  className={`rounded border px-1.5 py-0.5 font-mono text-[11px] font-medium ${
                    overview?.auto_running
                      ? "border-emerald-300 bg-emerald-50 text-emerald-700 dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-300"
                      : "border-slate-300 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-400"
                  }`}
                >
                  {overview?.auto_running ? "AUTO: ON" : "AUTO: PAUSED"}
                </span>
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Binance Public Data · TF {overview?.timeframe || "15m"} · Regime Gate:{" "}
                {overview?.ignore_regime_gate ? "Bypassed (Eksperimen)" : "Strict"}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() =>
                runAction("toggle", async () => {
                  const next = !overview?.auto_running;
                  await postJson("/api/bot/toggle", { running: next });
                  return next ? "Auto-loop diaktifkan" : "Auto-loop dijeda";
                })
              }
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-600 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
            >
              {overview?.auto_running ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
              {overview?.auto_running ? "Pause Auto" : "Start Auto"}
            </button>

            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() =>
                runAction("tick", async () => {
                  const res = await postJson("/api/bot/tick");
                  return `Tick selesai: ${res.actions.join(" | ")}`;
                })
              }
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-md bg-blue-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-800 focus:outline-none focus:ring-2 focus:ring-blue-600 disabled:opacity-50"
            >
              <Activity className="h-3.5 w-3.5" />
              {busyAction === "tick" ? "Running..." : "Run Tick Now"}
            </button>

            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() =>
                runAction("telegram", async () => {
                  await postJson("/api/telegram/test");
                  return "Laporan test terkirim ke Telegram";
                })
              }
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-600 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
            >
              <Send className="h-3.5 w-3.5" />
              Test Telegram
            </button>

            <button
              type="button"
              onClick={() => openSettingsModal("bot")}
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
            >
              <Settings className="h-3.5 w-3.5" />
              Settings
            </button>

            <button
              type="button"
              aria-label="Toggle theme"
              onClick={() => setDark((d) => !d)}
              className="inline-flex min-h-[38px] min-w-[38px] items-center justify-center rounded-md border border-slate-300 bg-white text-slate-700 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-5 px-4 py-5 sm:px-6">
        {banner && (
          <div
            role="status"
            className={`flex items-center justify-between rounded-md border px-4 py-2.5 text-sm ${
              banner.type === "ok"
                ? "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200"
                : "border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-800 dark:bg-rose-950/50 dark:text-rose-200"
            }`}
          >
            <span>{banner.text}</span>
            <button type="button" onClick={() => setBanner(null)} className="ml-4 text-xs underline hover:no-underline">
              Tutup
            </button>
          </div>
        )}

        {/* Bot Decision & Advice Strip */}
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-4 py-2.5 text-xs shadow-xs dark:border-slate-800 dark:bg-[#0E1223]">
          <div className="flex items-center gap-2.5">
            <span
              className={`h-2 w-2 rounded-full ${
                overview?.auto_running ? "bg-emerald-500" : "bg-slate-400"
              }`}
            />
            <span className="text-slate-700 dark:text-slate-200">{botAdviceText}</span>
          </div>
          <span className="font-mono text-[11px] text-slate-400">
            Last tick: {overview?.last_tick_at ? fmtTime(overview.last_tick_at) : "Belum pernah"}
          </span>
        </div>

        {/* Clickable Live Market Strip */}
        {overview && Object.keys(overview.tickers).length > 0 && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 bg-white px-4 py-2.5 text-xs shadow-xs dark:border-slate-800 dark:bg-[#0E1223]">
            <span className="mr-1 font-medium text-slate-500 dark:text-slate-400">Pilih Pair:</span>
            {Object.values(overview.tickers).map((t) => {
              const active = selectedSymbol === t.symbol;
              return (
                <button
                  key={t.symbol}
                  type="button"
                  onClick={() => setSelectedSymbol(t.symbol)}
                  className={`flex cursor-pointer items-center gap-2 rounded-md border px-2.5 py-1 font-mono tabular-nums transition-all ${
                    active
                      ? "border-emerald-500/70 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                      : "border-slate-200 bg-slate-50 hover:border-slate-300 hover:bg-slate-100 dark:border-slate-800 dark:bg-[#151B2E] dark:hover:border-slate-700 dark:hover:bg-[#1A2238]"
                  }`}
                >
                  <span className="font-semibold">{t.symbol}</span>
                  <span>{fmtUsd(t.last)}</span>
                  <span className={t.percentage >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}>
                    {t.percentage >= 0 ? "+" : ""}
                    {t.percentage.toFixed(2)}%
                  </span>
                </button>
              );
            })}
          </div>
        )}

        {/* Top Decision & Account Cards */}
        <section className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          {/* Card 1: Account & Performance */}
          <div className="rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Dry-Run Portfolio
              </h2>
              <span className="font-mono text-xs text-slate-500 dark:text-slate-400">
                Modal: {fmtUsd(overview?.account.initial_capital_usdt)}
              </span>
            </div>

            <div className="mt-3 flex items-baseline gap-3">
              <span className="font-mono text-2xl font-bold tabular-nums">
                {fmtUsd(overview?.account.total_equity_usdt)}
              </span>
              <span className="font-mono text-xs text-slate-500 dark:text-slate-400">
                ~Rp {(overview?.account.total_equity_idr ?? 0).toLocaleString("id-ID")}
              </span>
            </div>

            <div className="mt-4 grid grid-cols-2 gap-3 border-t border-slate-100 pt-3 text-xs dark:border-slate-800">
              <div>
                <div className="text-slate-500 dark:text-slate-400">Realized PnL</div>
                <div
                  className={`font-mono text-sm font-semibold tabular-nums ${
                    (overview?.account.realized_pnl_usdt ?? 0) >= 0
                      ? "text-emerald-600 dark:text-emerald-400"
                      : "text-rose-600 dark:text-rose-400"
                  }`}
                >
                  {fmtSignedUsd(overview?.account.realized_pnl_usdt)} ({overview?.account.realized_pnl_pct ?? 0}%)
                </div>
              </div>
              <div>
                <div className="text-slate-500 dark:text-slate-400">Unrealized PnL</div>
                <div
                  className={`font-mono text-sm font-semibold tabular-nums ${
                    (overview?.account.unrealized_pnl_usdt ?? 0) >= 0
                      ? "text-emerald-600 dark:text-emerald-400"
                      : "text-rose-600 dark:text-rose-400"
                  }`}
                >
                  {fmtSignedUsd(overview?.account.unrealized_pnl_usdt)}
                </div>
              </div>
              <div>
                <div className="text-slate-500 dark:text-slate-400">Free Cash</div>
                <div className="font-mono font-medium tabular-nums">{fmtUsd(overview?.account.free_cash_usdt)}</div>
              </div>
              <div>
                <div className="text-slate-500 dark:text-slate-400">Win Rate / Closed</div>
                <div className="font-mono font-medium tabular-nums">
                  {overview?.account.win_rate_pct ?? 0}% ({overview?.account.total_closed_trades ?? 0} trades)
                </div>
              </div>
            </div>
          </div>

          {/* Card 2: Drawdown Circuit Breaker */}
          <div className="rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Drawdown Circuit Breaker
              </h2>
              <span className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-xs font-semibold ${cbColor}`}>
                {cbRec === "TRADING_ALLOWED" ? (
                  <CheckCircle2 className="h-3.5 w-3.5" />
                ) : cbRec === "COOLDOWN" ? (
                  <AlertTriangle className="h-3.5 w-3.5" />
                ) : (
                  <ShieldAlert className="h-3.5 w-3.5" />
                )}
                {cbRec}
              </span>
            </div>

            <p className="mt-3 text-xs leading-relaxed text-slate-600 dark:text-slate-300">
              {overview?.circuit_breaker.rationale || "Memuat status risk gate..."}
            </p>

            <div className="mt-4 grid grid-cols-3 gap-2 border-t border-slate-100 pt-3 text-xs dark:border-slate-800">
              <div>
                <div className="text-slate-500 dark:text-slate-400">Today PnL</div>
                <div className="font-mono font-medium tabular-nums">
                  {fmtSignedUsd(overview?.circuit_breaker.metrics.realized_pnl_today_usdt)}
                </div>
              </div>
              <div>
                <div className="text-slate-500 dark:text-slate-400">WTD PnL</div>
                <div className="font-mono font-medium tabular-nums">
                  {fmtSignedUsd(overview?.circuit_breaker.metrics.realized_pnl_wtd_usdt)}
                </div>
              </div>
              <div>
                <div className="text-slate-500 dark:text-slate-400">Loss Streak</div>
                <div className="font-mono font-medium tabular-nums">
                  {overview?.circuit_breaker.metrics.consecutive_losses ?? 0}
                </div>
              </div>
            </div>
          </div>

          {/* Card 3: Crypto Regime Analyzer */}
          <div className="rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Crypto Regime Analyzer
              </h2>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() =>
                  runAction("regime", async () => {
                    const res = await postJson("/api/regime/refresh");
                    return `Regime diperbarui: ${res.zone} (${res.score}/100)`;
                  })
                }
                className="inline-flex items-center gap-1 text-xs font-medium text-blue-700 hover:underline disabled:opacity-50 dark:text-blue-400"
              >
                <RefreshCw className={`h-3 w-3 ${busyAction === "regime" ? "animate-spin" : ""}`} />
                Refresh
              </button>
            </div>

            {overview?.regime ? (
              <>
                <div className="mt-3 flex items-center gap-3">
                  <span className="font-mono text-2xl font-bold tabular-nums">{overview.regime.score}/100</span>
                  <span className={`rounded border px-2 py-0.5 font-mono text-xs font-semibold ${regimeColor}`}>
                    {overview.regime.zone}
                  </span>
                </div>
                <p className="mt-2 text-xs text-slate-600 dark:text-slate-300">{overview.regime.guidance}</p>
              </>
            ) : (
              <p className="mt-3 text-xs text-slate-500 dark:text-slate-400">
                Belum ada snapshot regime. Klik Refresh atau Run Tick Now.
              </p>
            )}
          </div>
        </section>

        {/* Interactive Chart + Trade Planner / Position Sizer */}
        <section className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <div className="rounded-lg border border-slate-200 bg-white p-5 lg:col-span-2 dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <h2 className="font-mono text-sm font-bold">{selectedSymbol}</h2>
                <span
                  className={`rounded border px-1.5 py-0.5 font-mono text-[11px] font-semibold ${
                    chartData?.evaluation.signal === "BUY"
                      ? "border-emerald-300 bg-emerald-50 text-emerald-700 dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-300"
                      : chartData?.evaluation.signal === "SELL"
                      ? "border-rose-300 bg-rose-50 text-rose-700 dark:border-rose-800 dark:bg-rose-950/50 dark:text-rose-300"
                      : "border-slate-300 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
                  }`}
                >
                  {chartData?.evaluation.signal === "SELL" ? "SHORT" : chartData?.evaluation.signal || "HOLD"}
                </span>
              </div>
              <div className="flex items-center gap-1">
                {["5m", "15m", "1h", "4h"].map((tf) => (
                  <button
                    key={tf}
                    type="button"
                    onClick={() => setChartTf(tf)}
                    className={`rounded px-2 py-1 font-mono text-xs font-medium ${
                      chartTf === tf
                        ? "bg-blue-700 text-white"
                        : "bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
                    }`}
                  >
                    {tf}
                  </button>
                ))}
              </div>
            </div>

            <PriceChart
              candles={chartData?.candles ?? []}
              stopLoss={parseFloat(planSl) || undefined}
              takeProfit={parseFloat(planTp) || undefined}
            />

            <p className="mt-2.5 text-xs text-slate-600 dark:text-slate-300">
              <strong>Evaluasi Sinyal:</strong> {chartData?.evaluation.reason || "Memuat analisis..."}
            </p>
          </div>

          {/* Interactive Position Sizer & Dry-Run Simulator */}
          <div className="rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
              Trade Planner & Simulator ({selectedSymbol})
            </h2>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              Uji perhitungan risiko & buka posisi simulasi manual kapan saja.
            </p>

            <div className="mt-4 space-y-3 text-xs">
              <div>
                <div className="mb-1 flex items-center justify-between">
                  <label className="font-medium text-slate-600 dark:text-slate-300">Stop-Loss (USDT)</label>
                  <div className="flex gap-1 font-mono text-[10px]">
                    {[1, 2, 3].map((pct) => (
                      <button
                        key={pct}
                        type="button"
                        onClick={() => applySlPercent(pct)}
                        className="cursor-pointer rounded border border-slate-300 px-1.5 py-0.5 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                      >
                        -{pct}%
                      </button>
                    ))}
                  </div>
                </div>
                <input
                  type="number"
                  step="any"
                  value={planSl}
                  onChange={(e) => setPlanSl(e.target.value)}
                  className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-sm focus:border-emerald-500 focus:outline-none dark:border-slate-700 dark:bg-[#070B14]"
                />
              </div>
              <div>
                <div className="mb-1 flex items-center justify-between">
                  <label className="font-medium text-slate-600 dark:text-slate-300">Take-Profit (USDT)</label>
                  <div className="flex gap-1 font-mono text-[10px]">
                    {[1.5, 2, 3].map((rr) => (
                      <button
                        key={rr}
                        type="button"
                        onClick={() => applyRrTarget(rr)}
                        className="cursor-pointer rounded border border-slate-300 px-1.5 py-0.5 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                      >
                        {rr}R
                      </button>
                    ))}
                  </div>
                </div>
                <input
                  type="number"
                  step="any"
                  value={planTp}
                  onChange={(e) => setPlanTp(e.target.value)}
                  className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-sm focus:border-emerald-500 focus:outline-none dark:border-slate-700 dark:bg-[#070B14]"
                />
              </div>
              <div>
                <div className="mb-1 flex items-center justify-between">
                  <label className="font-medium text-slate-600 dark:text-slate-300">Risk per Trade (%)</label>
                  <div className="flex gap-1 font-mono text-[10px]">
                    {[0.5, 1, 2, 3].map((r) => (
                      <button
                        key={r}
                        type="button"
                        onClick={() => setPlanRiskPct(String(r))}
                        className={`cursor-pointer rounded border px-1.5 py-0.5 ${
                          Number(planRiskPct) === r
                            ? "border-emerald-500 bg-emerald-500/15 text-emerald-500"
                            : "border-slate-300 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                        }`}
                      >
                        {r}%
                      </button>
                    ))}
                  </div>
                </div>
                <input
                  type="number"
                  step="0.25"
                  min="0.1"
                  max="10"
                  value={planRiskPct}
                  onChange={(e) => setPlanRiskPct(e.target.value)}
                  className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-sm focus:border-emerald-500 focus:outline-none dark:border-slate-700 dark:bg-[#070B14]"
                />
              </div>

              <div className="grid grid-cols-2 gap-2 rounded border border-slate-200 bg-slate-50 p-3 font-mono dark:border-slate-800 dark:bg-slate-950/60">
                <div>
                  <div className="font-sans text-[11px] text-slate-500">Est. Qty</div>
                  <div className="font-semibold tabular-nums">{plannerPreview.qty}</div>
                </div>
                <div>
                  <div className="font-sans text-[11px] text-slate-500">Notional</div>
                  <div className="font-semibold tabular-nums">{fmtUsd(plannerPreview.notional)}</div>
                </div>
                <div>
                  <div className="font-sans text-[11px] text-slate-500">Max Risk</div>
                  <div className="font-semibold text-rose-600 tabular-nums dark:text-rose-400">
                    -{fmtUsd(plannerPreview.riskUsd)}
                  </div>
                </div>
                <div>
                  <div className="font-sans text-[11px] text-slate-500">Reward : Risk</div>
                  <div className="font-semibold text-emerald-600 tabular-nums dark:text-emerald-400">
                    {plannerPreview.rr}R
                  </div>
                </div>
              </div>

              <button
                type="button"
                disabled={!plannerPreview.valid || busyAction !== null}
                onClick={() =>
                  runAction("sim-buy", async () => {
                    const res = await postJson("/api/positions/simulate-buy", {
                      symbol: selectedSymbol,
                      stop_loss: parseFloat(planSl),
                      take_profit: parseFloat(planTp),
                      risk_pct: parseFloat(planRiskPct),
                    });
                    setActiveTab("positions");
                    return `Simulasi BUY ${res.symbol} @ ${fmtUsd(res.entry_price)} berhasil dibuka`;
                  })
                }
                className="w-full rounded-md bg-blue-700 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-800 disabled:cursor-not-allowed disabled:opacity-50"
              >
                Simulate Dry-Run Buy ({selectedSymbol})
              </button>
            </div>
          </div>
        </section>

        {/* Regime 6-Component Breakdown with Visual Bars */}
        {overview?.regime && (
          <section className="rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-sm font-semibold">Breakdown 6 Komponen Crypto Regime</h2>
              <span className="text-xs text-slate-500 dark:text-slate-400">
                Diperbarui: {fmtTime(overview.regime.created_at)}
              </span>
            </div>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
              {Object.entries(overview.regime.components).map(([key, comp]) => {
                const barColor =
                  comp.score >= 80
                    ? "bg-emerald-600"
                    : comp.score >= 40
                    ? "bg-amber-500"
                    : "bg-rose-600";
                return (
                  <div
                    key={key}
                    className="rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-950/60"
                  >
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-medium text-slate-700 dark:text-slate-200">
                        {COMPONENT_LABELS[key] || key}
                      </span>
                      <span className="font-mono font-semibold tabular-nums">
                        {comp.data_available ? `${comp.score}/100` : "N/A"}
                      </span>
                    </div>
                    <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                      <div
                        className={`h-full ${comp.data_available ? barColor : "bg-slate-400"}`}
                        style={{ width: `${comp.data_available ? Math.max(4, comp.score) : 0}%` }}
                      />
                    </div>
                    <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">{comp.signal}</p>
                  </div>
                );
              })}
            </div>
          </section>
        )}

        {/* Tabs: Open Positions / Watchlist Scanner / Trade History & Postmortem / Engine Logs */}
        <section className="rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap border-b border-slate-200 px-4 dark:border-slate-800">
            {(
              [
                { id: "positions", label: `Open Positions (${openPositions.length})` },
                { id: "scanner", label: `Watchlist Scanner (${scanner.length})` },
                {
                  id: "ai",
                  label: overview?.llm_veto?.active ? "AI News Analyst (VETO)" : "AI News & Analyst",
                },
                { id: "backtest", label: "Strategy Backtest" },
                { id: "history", label: `Trade History & Postmortem (${closedPositions.length})` },
                { id: "logs", label: `Engine Logs (${logs.length})` },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`border-b-2 px-4 py-3 text-xs font-semibold transition-colors ${
                  activeTab === tab.id
                    ? "border-blue-700 text-blue-700 dark:border-blue-400 dark:text-blue-400"
                    : "border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200"
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>

          <div className="p-4">
            {activeTab === "positions" && (
              <div className="overflow-x-auto">
                {openPositions.length === 0 ? (
                  <p className="py-6 text-center text-sm text-slate-500 dark:text-slate-400">
                    Tidak ada posisi terbuka saat ini. Gunakan <strong>Trade Planner</strong> di atas untuk simulasi atau klik{" "}
                    <strong>Run Tick Now</strong>.
                  </p>
                ) : (
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 text-slate-500 dark:border-slate-800 dark:text-slate-400">
                        <th className="pb-2 font-medium">Pair</th>
                        <th className="pb-2 font-medium">Qty</th>
                        <th className="pb-2 font-medium">Entry</th>
                        <th className="pb-2 font-medium">Current</th>
                        <th className="pb-2 font-medium">Stop-Loss</th>
                        <th className="pb-2 font-medium">Take-Profit</th>
                        <th className="pb-2 font-medium">Unrealized PnL</th>
                        <th className="pb-2 font-medium">Aksi</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {openPositions.map((pos) => {
                        const cur = pos.current_price ?? pos.entry_price;
                        const span = Math.max(1e-9, pos.take_profit - pos.stop_loss);
                        const progressPct = Math.max(0, Math.min(100, ((cur - pos.stop_loss) / span) * 100));
                        return (
                          <tr key={pos.id}>
                            <td className="py-3 font-mono font-semibold">{pos.symbol}</td>
                            <td className="py-3 font-mono tabular-nums">{pos.quantity}</td>
                            <td className="py-3 font-mono tabular-nums">{fmtUsd(pos.entry_price)}</td>
                            <td className="py-3">
                              <div className="font-mono tabular-nums">{fmtUsd(cur)}</div>
                              <div className="mt-1 h-1.5 w-24 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                                <div
                                  className={`h-full ${
                                    cur >= pos.entry_price ? "bg-emerald-500" : "bg-rose-500"
                                  }`}
                                  style={{ width: `${progressPct}%` }}
                                />
                              </div>
                            </td>
                            <td className="py-3 font-mono tabular-nums text-rose-600 dark:text-rose-400">
                              {fmtUsd(pos.stop_loss)}
                            </td>
                            <td className="py-3 font-mono tabular-nums text-emerald-600 dark:text-emerald-400">
                              {fmtUsd(pos.take_profit)}
                            </td>
                            <td
                              className={`py-3 font-mono font-semibold tabular-nums ${
                                (pos.unrealized_pnl_usdt ?? 0) >= 0
                                  ? "text-emerald-600 dark:text-emerald-400"
                                  : "text-rose-600 dark:text-rose-400"
                              }`}
                            >
                              {fmtSignedUsd(pos.unrealized_pnl_usdt)} ({pos.unrealized_r ?? 0}R)
                            </td>
                            <td className="py-3">
                              <button
                                type="button"
                                disabled={busyAction !== null}
                                onClick={() =>
                                  runAction(`close-${pos.id}`, async () => {
                                    await postJson(`/api/positions/${pos.id}/close`);
                                    return `Posisi ${pos.symbol} ditutup manual`;
                                  })
                                }
                                className="cursor-pointer rounded border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
                              >
                                Close Now
                              </button>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                )}
              </div>
            )}

            {activeTab === "scanner" && (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-200 text-slate-500 dark:border-slate-800 dark:text-slate-400">
                      <th className="pb-2 font-medium">Pair</th>
                      <th className="pb-2 font-medium">Close</th>
                      <th className="pb-2 font-medium">EMA20 / EMA50</th>
                      <th className="pb-2 font-medium">RSI14</th>
                      <th className="pb-2 font-medium">Signal</th>
                      <th className="pb-2 font-medium">Catatan</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {scanner.map((item) => (
                      <tr
                        key={item.symbol}
                        onClick={() => setSelectedSymbol(item.symbol)}
                        className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/50"
                      >
                        <td className="py-3 font-mono font-semibold text-blue-700 dark:text-blue-400">{item.symbol}</td>
                        <td className="py-3 font-mono tabular-nums">{fmtUsd(item.close)}</td>
                        <td className="py-3 font-mono tabular-nums">
                          {fmtUsd(item.ema20)} / {fmtUsd(item.ema50)}
                        </td>
                        <td className="py-3 font-mono tabular-nums">{item.rsi14 ?? "-"}</td>
                        <td className="py-3 font-mono font-semibold">
                          <span
                            className={`rounded px-1.5 py-0.5 text-[11px] ${
                              item.signal === "BUY"
                                ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300"
                                : item.signal === "SELL"
                                ? "bg-rose-100 text-rose-700 dark:bg-rose-950 dark:text-rose-300"
                                : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"
                            }`}
                          >
                            {item.signal === "SELL" ? "SHORT" : item.signal}
                            {item.grade ? ` [${item.grade}]` : ""}
                          </span>
                        </td>
                        <td className="py-3 text-slate-600 dark:text-slate-300">{item.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {activeTab === "ai" && (
              <AiAnalystPanel
                analysis={overview?.llm_latest ?? null}
                veto={overview?.llm_veto}
                busy={busyAction === "llm-analyze"}
                onRunAnalysis={() =>
                  runAction("llm-analyze", async () => {
                    const res = await postJson("/api/llm/analyze");
                    return `Analisa AI selesai: ${res.market_bias} | Event Risk ${res.event_risk} | Veto: ${res.veto_new_entries ? "AKTIF" : "OFF"}`;
                  })
                }
                onOpenLlmSettings={() => openSettingsModal("llm")}
                onSelectPair={(sym) => {
                  setSelectedSymbol(sym);
                  window.scrollTo({ top: 0, behavior: "smooth" });
                }}
              />
            )}

            {activeTab === "backtest" && (
              <BacktestPanel
                pairs={overview?.pairs ?? ["BTC/USDT", "ETH/USDT", "SOL/USDT"]}
                defaultSymbol={selectedSymbol}
                defaultCapital={overview?.account.initial_capital_usdt ?? 62.5}
              />
            )}

            {activeTab === "history" && (
              <div className="overflow-x-auto">
                {closedPositions.length === 0 ? (
                  <p className="py-6 text-center text-sm text-slate-500 dark:text-slate-400">
                    Belum ada riwayat trade yang ditutup.
                  </p>
                ) : (
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 text-slate-500 dark:border-slate-800 dark:text-slate-400">
                        <th className="pb-2 font-medium">Closed</th>
                        <th className="pb-2 font-medium">Pair</th>
                        <th className="pb-2 font-medium">Entry → Exit</th>
                        <th className="pb-2 font-medium">Exit Reason</th>
                        <th className="pb-2 font-medium">PnL (USDT)</th>
                        <th className="pb-2 font-medium">Postmortem</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {closedPositions.map((pos) => (
                        <tr key={pos.id}>
                          <td className="py-3 text-slate-500 dark:text-slate-400">{fmtTime(pos.closed_at)}</td>
                          <td className="py-3 font-mono font-semibold">{pos.symbol}</td>
                          <td className="py-3 font-mono tabular-nums">
                            {fmtUsd(pos.entry_price)} → {fmtUsd(pos.exit_price)}
                          </td>
                          <td className="py-3 font-mono">{pos.exit_reason}</td>
                          <td
                            className={`py-3 font-mono font-semibold tabular-nums ${
                              (pos.realized_pnl_usdt ?? 0) >= 0
                                ? "text-emerald-600 dark:text-emerald-400"
                                : "text-rose-600 dark:text-rose-400"
                            }`}
                          >
                            {fmtSignedUsd(pos.realized_pnl_usdt)} ({pos.r_multiple ?? 0}R)
                          </td>
                          <td className="py-3 text-slate-600 dark:text-slate-300">{pos.postmortem_note}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}

            {activeTab === "logs" && (
              <div className="max-h-96 space-y-1.5 overflow-y-auto font-mono text-xs">
                {logs.length === 0 ? (
                  <p className="py-6 text-center font-sans text-sm text-slate-500 dark:text-slate-400">
                    Belum ada log aktivitas.
                  </p>
                ) : (
                  logs.map((lg) => (
                    <div
                      key={lg.id}
                      className="flex flex-wrap items-baseline gap-2 rounded bg-slate-50 px-2.5 py-1.5 dark:bg-slate-950/60"
                    >
                      <span className="text-slate-400">{fmtTime(lg.created_at)}</span>
                      <span
                        className={`rounded px-1 text-[10px] font-semibold ${
                          lg.level === "ERROR"
                            ? "bg-rose-100 text-rose-700 dark:bg-rose-950 dark:text-rose-300"
                            : lg.level === "WARN"
                            ? "bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-300"
                            : "bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
                        }`}
                      >
                        {lg.level}
                      </span>
                      <span className="text-blue-700 dark:text-blue-400">[{lg.category}]</span>
                      <span className="text-slate-700 dark:text-slate-200">{lg.message}</span>
                    </div>
                  ))
                )}
              </div>
            )}
          </div>
        </section>
      </main>

      {/* Runtime & AI Provider Settings Modal */}
      {showSettings && rtForm && llmForm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4">
          <div className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-lg border border-slate-200 bg-white p-5 shadow-xl dark:border-slate-800 dark:bg-[#0E1223]">
            <div className="flex items-center justify-between border-b border-slate-200 pb-3 dark:border-slate-800">
              <h3 className="text-sm font-semibold">Pengaturan Bot &amp; AI Provider</h3>
              <button
                type="button"
                onClick={() => setShowSettings(false)}
                className="cursor-pointer text-slate-400 hover:text-slate-600"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Settings Modal Tabs */}
            <div className="mt-3 flex gap-1 border-b border-slate-200 dark:border-slate-800">
              <button
                type="button"
                onClick={() => setSettingsTab("bot")}
                className={`cursor-pointer border-b-2 px-3 py-2 text-xs font-semibold transition-colors ${
                  settingsTab === "bot"
                    ? "border-emerald-500 text-emerald-600 dark:text-emerald-400"
                    : "border-transparent text-slate-500 hover:text-slate-700 dark:text-slate-400"
                }`}
              >
                Bot &amp; Risiko
              </button>
              <button
                type="button"
                onClick={() => setSettingsTab("llm")}
                className={`cursor-pointer border-b-2 px-3 py-2 text-xs font-semibold transition-colors ${
                  settingsTab === "llm"
                    ? "border-emerald-500 text-emerald-600 dark:text-emerald-400"
                    : "border-transparent text-slate-500 hover:text-slate-700 dark:text-slate-400"
                }`}
              >
                AI / LLM Provider
              </button>
            </div>

            <div className="mt-4">
              {settingsTab === "bot" ? (
                <div className="space-y-3 text-xs">
              <div>
                <label className="mb-1 block font-medium">Modal Awal Simulasi (USDT)</label>
                <input
                  type="number"
                  step="any"
                  value={rtForm.initial_capital_usdt}
                  onChange={(e) => setRtForm({ ...rtForm, initial_capital_usdt: Number(e.target.value) })}
                  className="w-full rounded border border-slate-300 px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-950"
                />
              </div>
              <div>
                <div className="mb-1 flex items-center justify-between">
                  <label className="font-medium">Trading Pairs ({rtForm.pairs_list.length} dipilih)</label>
                  <div className="flex gap-1.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => {
                        const next = POPULAR_PAIRS.slice(0, 3);
                        setRtForm({ ...rtForm, pairs_list: next, trading_pairs: next.join(", ") });
                      }}
                      className="rounded border border-slate-300 px-1.5 py-0.5 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                    >
                      Top 3
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        const next = POPULAR_PAIRS.slice(0, 6);
                        setRtForm({ ...rtForm, pairs_list: next, trading_pairs: next.join(", ") });
                      }}
                      className="rounded border border-slate-300 px-1.5 py-0.5 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                    >
                      Top 6
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        const next = POPULAR_PAIRS.slice(0, 10);
                        setRtForm({ ...rtForm, pairs_list: next, trading_pairs: next.join(", ") });
                      }}
                      className="rounded border border-slate-300 px-1.5 py-0.5 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                    >
                      Top 10
                    </button>
                  </div>
                </div>

                {/* Selected Pair Chips */}
                <div className="mb-2 flex flex-wrap gap-1.5 rounded border border-slate-200 bg-slate-50 p-2 dark:border-slate-800 dark:bg-slate-950/60">
                  {rtForm.pairs_list.map((pair) => (
                    <span
                      key={pair}
                      className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-0.5 font-mono text-[11px] font-medium dark:border-slate-700 dark:bg-slate-800"
                    >
                      {pair}
                      {rtForm.pairs_list.length > 1 && (
                        <button
                          type="button"
                          aria-label={`Hapus ${pair}`}
                          onClick={() => {
                            const next = rtForm.pairs_list.filter((p) => p !== pair);
                            setRtForm({ ...rtForm, pairs_list: next, trading_pairs: next.join(", ") });
                          }}
                          className="text-slate-400 hover:text-rose-600"
                        >
                          ×
                        </button>
                      )}
                    </span>
                  ))}
                </div>

                {/* Dropdown to add pair */}
                <select
                  value=""
                  onChange={(e) => {
                    const val = e.target.value;
                    if (!val || rtForm.pairs_list.includes(val)) return;
                    const next = [...rtForm.pairs_list, val];
                    setRtForm({ ...rtForm, pairs_list: next, trading_pairs: next.join(", ") });
                  }}
                  className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-950"
                >
                  <option value="">+ Tambah Pair dari Daftar Binance...</option>
                  {POPULAR_PAIRS.filter((p) => !rtForm.pairs_list.includes(p)).map((p) => (
                    <option key={p} value={p}>
                      {p}
                    </option>
                  ))}
                </select>
              </div>
              <div className="grid grid-cols-3 gap-2">
                <div>
                  <label className="mb-1 block font-medium">Timeframe</label>
                  <select
                    value={rtForm.timeframe}
                    onChange={(e) => setRtForm({ ...rtForm, timeframe: e.target.value })}
                    className="w-full rounded border border-slate-300 px-2 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-950"
                  >
                    {["5m", "15m", "1h", "4h", "1d"].map((tf) => (
                      <option key={tf} value={tf}>
                        {tf}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="mb-1 block font-medium">Risk / Trade %</label>
                  <input
                    type="number"
                    step="0.25"
                    value={rtForm.risk_per_trade_pct}
                    onChange={(e) => setRtForm({ ...rtForm, risk_per_trade_pct: Number(e.target.value) })}
                    className="w-full rounded border border-slate-300 px-2 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-950"
                  />
                </div>
                <div>
                  <label className="mb-1 block font-medium">Max Open</label>
                  <input
                    type="number"
                    min={1}
                    max={10}
                    value={rtForm.max_open_positions}
                    onChange={(e) => setRtForm({ ...rtForm, max_open_positions: Number(e.target.value) })}
                    className="w-full rounded border border-slate-300 px-2 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-950"
                  />
                </div>
              </div>
              <label className="flex items-center gap-2 pt-1">
                <input
                  type="checkbox"
                  checked={rtForm.ignore_regime_gate}
                  onChange={(e) => setRtForm({ ...rtForm, ignore_regime_gate: e.target.checked })}
                  className="rounded border-slate-300"
                />
                <span>Bypass Regime Gate (izinkan auto-entry meski RISK_OFF untuk eksperimen)</span>
              </label>

              <div className="space-y-2 rounded-md border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-950">
                <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                  Mode Strategi v3 (MTF + Futures 2-Arah Dry-Run)
                </div>
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={Boolean(rtForm.allow_short)}
                    onChange={(e) => setRtForm({ ...rtForm, allow_short: e.target.checked })}
                    className="rounded border-slate-300"
                  />
                  <span>Aktifkan SHORT (2-Arah: Long saat Bull, Short saat Bear/RISK_OFF)</span>
                </label>
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={rtForm.dynamic_risk ?? true}
                    onChange={(e) => setRtForm({ ...rtForm, dynamic_risk: e.target.checked })}
                    className="rounded border-slate-300"
                  />
                  <span>Dynamic Risk Sizing (Setup Grade A+ 1.35x / A 1.0x / B 0.75x)</span>
                </label>
                {rtForm.allow_short && (
                  <div className="flex items-center gap-2 pt-1">
                    <label className="font-medium">Leverage Isolated (1x–5x):</label>
                    <input
                      type="number"
                      min={1}
                      max={5}
                      step={0.5}
                      value={rtForm.leverage ?? 1}
                      onChange={(e) => setRtForm({ ...rtForm, leverage: Number(e.target.value) })}
                      className="w-20 rounded border border-slate-300 px-2 py-1 font-mono dark:border-slate-700 dark:bg-slate-900"
                    />
                  </div>
                )}
              </div>
                </div>
              ) : (
                <LlmSettingsSection
                  form={llmForm}
                  apiKeyInput={llmApiKeyInput}
                  clearApiKey={llmClearApiKey}
                  onChangeForm={setLlmForm}
                  onChangeApiKey={setLlmApiKeyInput}
                  onToggleClearApiKey={setLlmClearApiKey}
                />
              )}
            </div>

            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowSettings(false)}
                className="cursor-pointer rounded border border-slate-300 px-3 py-1.5 text-xs font-medium dark:border-slate-700"
              >
                Batal
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() =>
                  runAction("save-settings", async () => {
                    await postJson("/api/settings", rtForm);
                    await postJson("/api/llm/settings", {
                      enabled: llmForm.enabled,
                      veto_enabled: llmForm.veto_enabled,
                      auto_refresh_hours: llmForm.auto_refresh_hours,
                      provider: llmForm.provider,
                      base_url: llmForm.base_url,
                      model: llmForm.model,
                      api_key: llmApiKeyInput,
                      clear_api_key: llmClearApiKey,
                    });
                    setShowSettings(false);
                    return "Pengaturan Bot & AI Provider berhasil disimpan";
                  })
                }
                className="cursor-pointer rounded bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
              >
                Simpan Pengaturan
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
