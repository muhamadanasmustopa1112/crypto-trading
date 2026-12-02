import { useEffect, useMemo, useRef, useState } from "react";
import { RotateCcw, ZoomIn, ZoomOut } from "lucide-react";
import type { CandlePoint } from "../types";

interface PriceChartProps {
  candles: CandlePoint[];
  stopLoss?: number;
  takeProfit?: number;
  entryPrice?: number;
}

function fmtShortTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("id-ID", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function fmtAxisPrice(val: number): string {
  if (val >= 1000) return val.toFixed(0);
  if (val >= 10) return val.toFixed(2);
  return val.toFixed(4);
}

export function PriceChart({ candles, stopLoss, takeProfit, entryPrice }: PriceChartProps) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [hoverY, setHoverY] = useState<number | null>(null);
  const [visibleCount, setVisibleCount] = useState<number>(70);
  const [endOffset, setEndOffset] = useState<number>(0);
  const dragRef = useRef<{ active: boolean; startX: number; startOffset: number }>({
    active: false,
    startX: 0,
    startOffset: 0,
  });
  const [isDragging, setIsDragging] = useState(false);

  useEffect(() => {
    setEndOffset(0);
    setVisibleCount((prev) => Math.min(Math.max(20, prev), Math.max(20, candles.length)));
  }, [candles.length]);

  const maxOffset = Math.max(0, candles.length - visibleCount);
  const safeOffset = Math.min(endOffset, maxOffset);
  const sliceEnd = Math.max(0, candles.length - safeOffset);
  const sliceStart = Math.max(0, sliceEnd - visibleCount);

  const visibleCandles = useMemo(
    () => candles.slice(sliceStart, sliceEnd),
    [candles, sliceStart, sliceEnd]
  );

  const dims = { width: 760, height: 320, padLeft: 12, padRight: 72, padTop: 16, padBottom: 26 };
  const plotW = dims.width - dims.padLeft - dims.padRight;
  const plotH = dims.height - dims.padTop - dims.padBottom;
  const pricePlotH = plotH * 0.8;
  const volBaseY = dims.padTop + plotH;
  const volMaxH = plotH * 0.16;

  const bounds = useMemo(() => {
    if (visibleCandles.length === 0) return { min: 0, max: 1, maxVol: 1 };
    let min = Infinity;
    let max = -Infinity;
    let maxVol = 0;
    for (const c of visibleCandles) {
      min = Math.min(min, c.low, c.ema20, c.ema50, c.ema200 ?? c.low);
      max = Math.max(max, c.high, c.ema20, c.ema50, c.ema200 ?? c.high);
      if (c.volume && c.volume > maxVol) maxVol = c.volume;
    }
    if (stopLoss && stopLoss > 0) min = Math.min(min, stopLoss);
    if (takeProfit && takeProfit > 0) max = Math.max(max, takeProfit);
    if (entryPrice && entryPrice > 0) {
      min = Math.min(min, entryPrice);
      max = Math.max(max, entryPrice);
    }
    const pad = (max - min) * 0.08 || 1;
    return { min: min - pad, max: max + pad, maxVol: maxVol || 1 };
  }, [visibleCandles, stopLoss, takeProfit, entryPrice]);

  if (candles.length === 0) {
    return (
      <div className="flex h-80 items-center justify-center rounded-md border border-slate-200 bg-slate-50 text-xs text-slate-400 dark:border-slate-800 dark:bg-[#070B14]">
        Memuat data candlestick...
      </div>
    );
  }

  const yOf = (val: number) => {
    const ratio = (val - bounds.min) / (bounds.max - bounds.min || 1);
    return dims.padTop + pricePlotH - ratio * pricePlotH;
  };

  const priceFromY = (y: number) => {
    const ratio = (dims.padTop + pricePlotH - y) / pricePlotH;
    return bounds.min + ratio * (bounds.max - bounds.min);
  };

  const stepX = plotW / Math.max(1, visibleCandles.length);
  const candleW = Math.max(2, Math.min(10, stepX * 0.62));

  const ema20Path = visibleCandles
    .map((c, i) => `${i === 0 ? "M" : "L"} ${(dims.padLeft + (i + 0.5) * stepX).toFixed(1)} ${yOf(c.ema20).toFixed(1)}`)
    .join(" ");

  const ema50Path = visibleCandles
    .map((c, i) => `${i === 0 ? "M" : "L"} ${(dims.padLeft + (i + 0.5) * stepX).toFixed(1)} ${yOf(c.ema50).toFixed(1)}`)
    .join(" ");

  const ema200Path = visibleCandles.every((c) => typeof c.ema200 === "number")
    ? visibleCandles
        .map(
          (c, i) =>
            `${i === 0 ? "M" : "L"} ${(dims.padLeft + (i + 0.5) * stepX).toFixed(1)} ${yOf(c.ema200 as number).toFixed(1)}`
        )
        .join(" ")
    : "";

  const latestCandle = visibleCandles[visibleCandles.length - 1];
  const activeCandle = hoverIdx !== null && visibleCandles[hoverIdx] ? visibleCandles[hoverIdx] : latestCandle;
  const gridTicks = [0, 0.25, 0.5, 0.75, 1].map((t) => bounds.min + t * (bounds.max - bounds.min));

  const zoomBy = (delta: number) => {
    setVisibleCount((prev) => Math.max(20, Math.min(candles.length, prev + delta)));
  };

  const handleWheel = (e: React.WheelEvent<SVGSVGElement>) => {
    e.preventDefault();
    const step = Math.max(4, Math.round(visibleCount * 0.15));
    zoomBy(e.deltaY > 0 ? step : -step);
  };

  const handleMouseDown = (e: React.MouseEvent<SVGSVGElement>) => {
    dragRef.current = { active: true, startX: e.clientX, startOffset: safeOffset };
    setIsDragging(true);
  };

  const handleMouseMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (dragRef.current.active) {
      const dx = e.clientX - dragRef.current.startX;
      const pxPerCandle = Math.max(1, (rect.width * (plotW / dims.width)) / Math.max(1, visibleCount));
      const candleShift = Math.round(dx / pxPerCandle);
      const nextOffset = Math.max(0, Math.min(maxOffset, dragRef.current.startOffset + candleShift));
      setEndOffset(nextOffset);
      return;
    }
    const svgX = ((e.clientX - rect.left) / rect.width) * dims.width;
    const svgY = ((e.clientY - rect.top) / rect.height) * dims.height;
    const idx = Math.floor((svgX - dims.padLeft) / stepX);
    if (idx >= 0 && idx < visibleCandles.length) {
      setHoverIdx(idx);
    } else {
      setHoverIdx(null);
    }
    if (svgY >= dims.padTop && svgY <= dims.padTop + pricePlotH) {
      setHoverY(svgY);
    } else {
      setHoverY(null);
    }
  };

  const stopDrag = () => {
    dragRef.current.active = false;
    setIsDragging(false);
  };

  const startTimeLabel = visibleCandles[0] ? fmtShortTime(visibleCandles[0].time) : "";
  const midTimeLabel = visibleCandles[Math.floor(visibleCandles.length / 2)]
    ? fmtShortTime(visibleCandles[Math.floor(visibleCandles.length / 2)].time)
    : "";
  const endTimeLabel = latestCandle ? fmtShortTime(latestCandle.time) : "";
  const latestY = yOf(latestCandle.close);
  const latestIsUp = latestCandle.close >= latestCandle.open;

  return (
    <div className="space-y-2.5">
      {/* Hover OHLC Readout + Zoom Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[11px] text-slate-600 dark:text-slate-300">
          <span>
            O <strong className="tabular-nums">{activeCandle.open.toLocaleString("en-US")}</strong>
          </span>
          <span>
            H <strong className="tabular-nums">{activeCandle.high.toLocaleString("en-US")}</strong>
          </span>
          <span>
            L <strong className="tabular-nums">{activeCandle.low.toLocaleString("en-US")}</strong>
          </span>
          <span>
            C <strong className="tabular-nums">{activeCandle.close.toLocaleString("en-US")}</strong>
          </span>
          <span className="text-sky-600 dark:text-sky-400">
            EMA20 <strong className="tabular-nums">{activeCandle.ema20.toLocaleString("en-US")}</strong>
          </span>
          <span className="text-amber-600 dark:text-amber-400">
            EMA50 <strong className="tabular-nums">{activeCandle.ema50.toLocaleString("en-US")}</strong>
          </span>
          {typeof activeCandle.ema200 === "number" && (
            <span className="text-violet-600 dark:text-violet-400">
              EMA200 <strong className="tabular-nums">{activeCandle.ema200.toLocaleString("en-US")}</strong>
            </span>
          )}
          <span>
            RSI14 <strong className="tabular-nums">{activeCandle.rsi14}</strong>
          </span>
        </div>

        <div className="flex items-center gap-1">
          <button
            type="button"
            title="Zoom In"
            onClick={() => zoomBy(-15)}
            className="cursor-pointer rounded border border-slate-200 p-1 text-slate-600 transition-colors hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            title="Zoom Out"
            onClick={() => zoomBy(15)}
            className="cursor-pointer rounded border border-slate-200 p-1 text-slate-600 transition-colors hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            title="Reset Zoom & Pan"
            onClick={() => {
              setVisibleCount(Math.min(70, candles.length));
              setEndOffset(0);
            }}
            className="inline-flex cursor-pointer items-center gap-1 rounded border border-slate-200 px-1.5 py-1 text-[11px] text-slate-600 transition-colors hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
          >
            <RotateCcw className="h-3 w-3" />
            Reset
          </button>
        </div>
      </div>

      <div className="relative w-full overflow-hidden rounded-md border border-slate-200 bg-slate-50 dark:border-slate-800 dark:bg-[#070B14]">
        <svg
          viewBox={`0 0 ${dims.width} ${dims.height}`}
          className={`h-80 w-full select-none ${isDragging ? "cursor-grabbing" : "cursor-crosshair"}`}
          onWheel={handleWheel}
          onMouseDown={handleMouseDown}
          onMouseMove={handleMouseMove}
          onMouseUp={stopDrag}
          onMouseLeave={() => {
            stopDrag();
            setHoverIdx(null);
            setHoverY(null);
          }}
        >
          {/* Horizontal Price Grid */}
          {gridTicks.map((tick, idx) => {
            const y = yOf(tick);
            return (
              <g key={idx}>
                <line
                  x1={dims.padLeft}
                  y1={y}
                  x2={dims.width - dims.padRight}
                  y2={y}
                  stroke="currentColor"
                  className="text-slate-200 dark:text-slate-800/80"
                  strokeDasharray="2 3"
                />
                <text x={dims.width - dims.padRight + 6} y={y + 3} className="fill-slate-400 font-mono text-[10px]">
                  {fmtAxisPrice(tick)}
                </text>
              </g>
            );
          })}

          {/* Volume Histogram Bars */}
          {visibleCandles.map((c, i) => {
            if (!c.volume) return null;
            const cx = dims.padLeft + (i + 0.5) * stepX;
            const isUp = c.close >= c.open;
            const h = Math.max(1.5, (c.volume / bounds.maxVol) * volMaxH);
            return (
              <rect
                key={`v-${c.time}`}
                x={cx - candleW / 2}
                y={volBaseY - h}
                width={candleW}
                height={h}
                fill={isUp ? "rgba(34, 197, 94, 0.28)" : "rgba(239, 68, 68, 0.28)"}
              />
            );
          })}

          {/* Reference Levels: TP / SL */}
          {takeProfit && takeProfit > 0 && (
            <g>
              <line
                x1={dims.padLeft}
                y1={yOf(takeProfit)}
                x2={dims.width - dims.padRight}
                y2={yOf(takeProfit)}
                stroke="#22C55E"
                strokeWidth={1.2}
                strokeDasharray="4 3"
              />
              <text x={dims.padLeft + 4} y={yOf(takeProfit) - 4} className="fill-emerald-500 font-mono text-[10px] font-semibold">
                TP ${takeProfit.toLocaleString("en-US")}
              </text>
            </g>
          )}

          {stopLoss && stopLoss > 0 && (
            <g>
              <line
                x1={dims.padLeft}
                y1={yOf(stopLoss)}
                x2={dims.width - dims.padRight}
                y2={yOf(stopLoss)}
                stroke="#EF4444"
                strokeWidth={1.2}
                strokeDasharray="4 3"
              />
              <text x={dims.padLeft + 4} y={yOf(stopLoss) - 4} className="fill-rose-500 font-mono text-[10px] font-semibold">
                SL ${stopLoss.toLocaleString("en-US")}
              </text>
            </g>
          )}

          {/* EMA Lines */}
          {ema200Path && <path d={ema200Path} fill="none" stroke="#8B5CF6" strokeWidth={1.6} strokeDasharray="5 3" />}
          <path d={ema50Path} fill="none" stroke="#F59E0B" strokeWidth={1.5} />
          <path d={ema20Path} fill="none" stroke="#38BDF8" strokeWidth={1.5} />

          {/* Candlesticks */}
          {visibleCandles.map((c, i) => {
            const cx = dims.padLeft + (i + 0.5) * stepX;
            const isUp = c.close >= c.open;
            const color = isUp ? "#22C55E" : "#EF4444";
            const topY = yOf(Math.max(c.open, c.close));
            const botY = yOf(Math.min(c.open, c.close));
            const bodyH = Math.max(1.5, botY - topY);

            return (
              <g key={c.time}>
                <line x1={cx} y1={yOf(c.high)} x2={cx} y2={yOf(c.low)} stroke={color} strokeWidth={1} />
                <rect x={cx - candleW / 2} y={topY} width={candleW} height={bodyH} fill={color} rx={0.5} />
              </g>
            );
          })}

          {/* Current Price Line + Axis Tag */}
          <line
            x1={dims.padLeft}
            y1={latestY}
            x2={dims.width - dims.padRight}
            y2={latestY}
            stroke={latestIsUp ? "#22C55E" : "#EF4444"}
            strokeWidth={0.9}
            strokeDasharray="2 2"
            opacity={0.75}
          />
          <rect
            x={dims.width - dims.padRight + 2}
            y={latestY - 8}
            width={66}
            height={16}
            rx={3}
            fill={latestIsUp ? "#16A34A" : "#DC2626"}
          />
          <text
            x={dims.width - dims.padRight + 6}
            y={latestY + 3.5}
            className="fill-white font-mono text-[10px] font-semibold"
          >
            {fmtAxisPrice(latestCandle.close)}
          </text>

          {/* Interactive Crosshair (X + Y) */}
          {hoverIdx !== null && visibleCandles[hoverIdx] && (
            <line
              x1={dims.padLeft + (hoverIdx + 0.5) * stepX}
              y1={dims.padTop}
              x2={dims.padLeft + (hoverIdx + 0.5) * stepX}
              y2={dims.height - dims.padBottom}
              stroke="#64748B"
              strokeDasharray="3 3"
            />
          )}
          {hoverY !== null && (
            <g>
              <line
                x1={dims.padLeft}
                y1={hoverY}
                x2={dims.width - dims.padRight}
                y2={hoverY}
                stroke="#64748B"
                strokeDasharray="3 3"
              />
              <rect
                x={dims.width - dims.padRight + 2}
                y={hoverY - 8}
                width={66}
                height={16}
                rx={3}
                fill="#334155"
              />
              <text
                x={dims.width - dims.padRight + 6}
                y={hoverY + 3.5}
                className="fill-slate-100 font-mono text-[10px]"
              >
                {fmtAxisPrice(priceFromY(hoverY))}
              </text>
            </g>
          )}

          {/* Bottom Time Axis Labels */}
          <text x={dims.padLeft} y={dims.height - 7} className="fill-slate-400 font-mono text-[10px]">
            {startTimeLabel}
          </text>
          <text
            x={dims.padLeft + plotW / 2}
            y={dims.height - 7}
            textAnchor="middle"
            className="fill-slate-400 font-mono text-[10px]"
          >
            {midTimeLabel}
          </text>
          <text
            x={dims.width - dims.padRight}
            y={dims.height - 7}
            textAnchor="end"
            className="fill-slate-400 font-mono text-[10px]"
          >
            {endTimeLabel}
          </text>
        </svg>
      </div>
      <p className="text-[11px] text-slate-400">
        Scroll mouse untuk zoom ({visibleCandles.length}/{candles.length} candle) · Klik & geser untuk pan histori · Volume bar di bawah
      </p>
    </div>
  );
}
