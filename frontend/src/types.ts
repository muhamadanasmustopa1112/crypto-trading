export interface RegimeComponent {
  score: number;
  data_available: boolean;
  signal: string;
}

export interface RegimeData {
  id: number;
  score: number;
  zone: "RISK_ON" | "NEUTRAL" | "RISK_OFF";
  guidance: string;
  components: Record<string, RegimeComponent>;
  created_at: string;
}

export interface TriggeredRule {
  rule: string;
  threshold_pct?: number;
  threshold?: number;
  observed_usdt?: number;
  observed?: number;
  active_until: string;
  detail: string;
}

export interface CircuitBreakerData {
  recommendation: "TRADING_ALLOWED" | "COOLDOWN" | "HALTED";
  triggered_rules: TriggeredRule[];
  metrics: {
    realized_pnl_today_usdt: number;
    realized_pnl_wtd_usdt: number;
    realized_pnl_mtd_usdt: number;
    consecutive_losses: number;
    last_loss_exit_at: string | null;
  };
  account_equity_usdt: number;
  rationale: string;
}

export interface AccountSummary {
  initial_capital_usdt: number;
  cash_equity_usdt: number;
  free_cash_usdt: number;
  allocated_usdt: number;
  realized_pnl_usdt: number;
  realized_pnl_pct: number;
  unrealized_pnl_usdt: number;
  total_equity_usdt: number;
  total_equity_idr: number;
  total_closed_trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number;
  profit_factor: number;
  open_positions_count: number;
}

export interface TickerInfo {
  symbol: string;
  last: number;
  percentage: number;
  quoteVolume: number;
}

export interface OverviewResponse {
  dry_run: boolean;
  auto_running: boolean;
  last_tick_at: string;
  telegram_configured: boolean;
  usdt_to_idr_rate: number;
  pairs: string[];
  timeframe: string;
  ignore_regime_gate?: boolean;
  tickers: Record<string, TickerInfo>;
  account: AccountSummary;
  circuit_breaker: CircuitBreakerData;
  regime: RegimeData | null;
  llm_veto?: LlmVetoInfo;
  llm_latest?: LlmAnalysisData | null;
}

export interface PositionRow {
  id: number;
  symbol: string;
  side: string;
  status: "OPEN" | "CLOSED";
  quantity: number;
  entry_price: number;
  stop_loss: number;
  take_profit: number;
  risk_usdt: number;
  entry_reason: string;
  regime_zone: string;
  regime_score: number;
  opened_at: string;
  closed_at: string | null;
  exit_price: number | null;
  exit_reason: string | null;
  realized_pnl_usdt: number | null;
  r_multiple: number | null;
  postmortem_note: string | null;
  current_price?: number;
  unrealized_pnl_usdt?: number;
  unrealized_r?: number;
}

export interface BotLogRow {
  id: number;
  level: string;
  category: string;
  message: string;
  created_at: string;
}

export interface CandlePoint {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
  ema20: number;
  ema50: number;
  ema200?: number;
  rsi14: number;
}

export interface ChartResponse {
  symbol: string;
  timeframe: string;
  candles: CandlePoint[];
  evaluation: {
    signal: string;
    reason: string;
    entry_price?: number;
    stop_loss?: number;
    take_profit?: number;
    metrics?: Record<string, number>;
  };
  suggested_sl: number;
  suggested_tp: number;
}

export interface ScannerItem {
  symbol: string;
  close?: number;
  ema20?: number;
  ema50?: number;
  ema200?: number;
  rsi14?: number;
  signal: string;
  grade?: string;
  htf_bias?: string;
  reason: string;
}

export interface RuntimeSettings {
  initial_capital_usdt: number;
  trading_pairs: string;
  pairs_list: string[];
  timeframe: string;
  risk_per_trade_pct: number;
  max_open_positions: number;
  ignore_regime_gate: boolean;
  allow_short: boolean;
  leverage: number;
  dynamic_risk: boolean;
}

export interface EquityCurvePoint {
  time: string;
  equity: number;
  buy_hold_equity: number;
}

export interface BacktestTrade {
  side?: string;
  grade?: string;
  entry_time: string;
  exit_time: string;
  entry_price: number;
  exit_price: number;
  stop_loss: number;
  take_profit: number;
  quantity: number;
  exit_reason: string;
  pnl_usdt: number;
  r_multiple: number;
  fee_usdt: number;
}

export interface BacktestResult {
  symbol: string;
  timeframe: string;
  strategy_version?: string;
  allow_short?: boolean;
  leverage?: number;
  dynamic_risk?: boolean;
  candles_analyzed: number;
  period_start: string;
  period_end: string;
  requested_days: number;
  effective_days: number;
  initial_capital_usdt: number;
  final_equity_usdt: number;
  net_pnl_usdt: number;
  total_return_pct: number;
  buy_and_hold_return_pct: number;
  max_drawdown_pct: number;
  total_trades: number;
  long_trades?: number;
  short_trades?: number;
  wins: number;
  losses: number;
  win_rate_pct: number;
  profit_factor: number;
  expectancy_r: number;
  total_fees_usdt: number;
  fee_pct: number;
  risk_pct: number;
  verdict: {
    status: "DEFENSIVE_CASH" | "INSUFFICIENT_SAMPLE" | "CONSTRUCTIVE" | "MARGINAL" | "NEGATIVE";
    summary: string;
  };
  equity_curve: EquityCurvePoint[];
  trades: BacktestTrade[];
}

export interface LlmProviderPreset {
  id: string;
  label: string;
  protocol: "antigravity_direct" | "openai_compatible" | "anthropic";
  default_base_url: string;
  default_model: string;
  requires_api_key: boolean;
  oauth_portal_url: string;
  hint: string;
}

export interface AntigravityStatus {
  connected: boolean;
  email: string;
  project_id: string;
  expires_at: number | null;
}

export interface LlmSettingsData {
  enabled: boolean;
  veto_enabled: boolean;
  auto_refresh_hours: number;
  provider: string;
  protocol: string;
  base_url: string;
  model: string;
  has_api_key: boolean;
  api_key_masked: string;
  antigravity_status?: AntigravityStatus;
  presets: LlmProviderPreset[];
}

export interface LlmVetoInfo {
  active: boolean;
  reason: string;
}

export interface LlmAnalysisData {
  id: number;
  provider: string;
  model: string;
  market_bias: "BULLISH" | "NEUTRAL" | "BEARISH";
  event_risk: "LOW" | "MEDIUM" | "HIGH";
  veto_new_entries: boolean;
  confidence_pct: number;
  recommended_posture: "AGGRESSIVE" | "SELECTIVE" | "DEFENSIVE_CASH";
  executive_summary: string;
  news_catalysts: Array<{ headline: string; impact: string; takeaway: string }>;
  pair_recommendations: Array<{ symbol: string; action: string; reason: string }>;
  strategy_adjustments: string[];
  headlines: Array<{ source: string; title: string; link: string; published: string; summary: string }>;
  created_at: string;
}
