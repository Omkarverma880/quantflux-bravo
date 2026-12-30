import React, { useState, useMemo } from 'react';
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, ReferenceLine,
} from 'recharts';
import { BarChart3 } from 'lucide-react';
import { computeHistoryAnalytics, filterHistoryByPeriod } from '../lib/tradeAnalytics';

const PERIOD_OPTIONS = [
  { k: 'today',    label: 'Today' },
  { k: 'week',     label: 'Week' },
  { k: 'month',    label: 'Month' },
  { k: 'year',     label: 'Year' },
  { k: 'lifetime', label: 'Lifetime' },
];

function fmtInrSigned(n) {
  if (n == null || isNaN(n)) return '—';
  const abs = Math.abs(n);
  const s = abs.toLocaleString('en-IN', { maximumFractionDigits: 0 });
  if (n > 0) return '+\u20B9' + s;
  if (n < 0) return '\u2212\u20B9' + s;
  return '\u20B9' + s;
}
function fmtInrPlain(n) {
  if (n == null || isNaN(n)) return '—';
  return '\u20B9' + Math.abs(n).toLocaleString('en-IN', { maximumFractionDigits: 0 });
}
function pnlTone(n) {
  if (n == null || n === 0) return 'text-gray-100';
  return n > 0 ? 'text-emerald-400' : 'text-red-400';
}

export default function AnalyticsOverview({ history }) {
  const [period, setPeriod] = useState('lifetime');

  const perPeriod = useMemo(() => {
    const out = {};
    for (const p of PERIOD_OPTIONS) {
      out[p.k] = computeHistoryAnalytics(filterHistoryByPeriod(history, p.k));
    }
    return out;
  }, [history]);

  const a = perPeriod[period] || perPeriod.lifetime;
  const periodLabel = PERIOD_OPTIONS.find((p) => p.k === period)?.label || period;

  const curve = useMemo(() => {
    const ordered = [...(a.perDay || [])].sort((x, y) => String(x.date).localeCompare(String(y.date)));
    let cum = 0;
    return ordered.map((d) => {
      cum += d.pnl;
      return { date: String(d.date).slice(5), pnl: Math.round(d.pnl), cum: Math.round(cum) };
    });
  }, [a.perDay]);

  const streakLabel = a.currentStreakLen > 0
    ? `${a.currentStreakLen}${a.currentStreakSign > 0 ? 'W' : 'L'}`
    : '—';
  const streakTone = a.currentStreakSign > 0 ? 'text-emerald-400'
                   : a.currentStreakSign < 0 ? 'text-red-400' : 'text-gray-100';

  return (
    <div className="bg-surface-1 border border-surface-3 rounded-xl p-4 space-y-4">
      {/* Header + period selector */}
      <div className="flex items-center gap-3 flex-wrap">
        <div className="flex items-center gap-2">
          <div className="w-6 h-6 rounded-md bg-brand-500/15 flex items-center justify-center">
            <BarChart3 className="w-3.5 h-3.5 text-brand-300" />
          </div>
          <h3 className="text-sm font-semibold text-white">Analytics</h3>
          <span className="text-[10px] text-gray-500">Realized P&amp;L via FIFO match &middot; same numbers as Trade History</span>
        </div>
        <div className="flex-1" />
        <div className="flex items-center gap-1 bg-surface-2 border border-surface-3 rounded-lg p-0.5">
          {PERIOD_OPTIONS.map((p) => (
            <button key={p.k} onClick={() => setPeriod(p.k)}
                    className={`text-[11px] px-2.5 py-1 rounded transition-colors ${
                      period === p.k
                        ? 'bg-brand-500/20 text-brand-200 font-semibold'
                        : 'text-gray-400 hover:text-gray-200'}`}>
              {p.label}
            </button>
          ))}
        </div>
      </div>

      {/* Hero row — 4 tiles */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <div className="bg-gradient-to-br from-brand-500/10 to-transparent border border-brand-500/30 rounded-lg p-4">
          <div className="text-[10px] text-brand-200/80 uppercase tracking-wider">Net P&amp;L &middot; {periodLabel}</div>
          <div className={`font-mono font-black text-3xl mt-1 ${pnlTone(a.totalPnl)}`}>
            {fmtInrSigned(a.totalPnl)}
          </div>
          <div className="text-[11px] text-gray-500 mt-1">
            {a.winDays}W &middot; {a.lossDays}L days &middot; {a.days} trading days
          </div>
        </div>
        <div className="bg-surface-2 border border-surface-3 rounded-lg p-4">
          <div className="text-[10px] text-gray-500 uppercase tracking-wider">Win rate &middot; {periodLabel}</div>
          <div className={`font-mono font-bold text-2xl mt-1 ${
            a.winRate == null ? 'text-gray-500'
            : a.winRate >= 55 ? 'text-emerald-400'
            : a.winRate >= 45 ? 'text-gray-100' : 'text-red-400'}`}>
            {a.winRate == null ? '—' : `${Math.round(a.winRate)}%`}
          </div>
          <WinRateMeter winRate={a.winRate == null ? null : Math.round(a.winRate)} />
          <div className="text-[10.5px] text-gray-500 font-mono mt-1">% of profitable days</div>
        </div>
        <div className="bg-surface-2 border border-surface-3 rounded-lg p-4">
          <div className="text-[10px] text-gray-500 uppercase tracking-wider">Fills</div>
          <div className="font-mono font-bold text-2xl mt-1 text-gray-100">
            {(a.filled || 0).toLocaleString('en-IN')}
          </div>
          <div className="text-[10.5px] text-gray-500 font-mono mt-1">{a.days} days with fills</div>
        </div>
        <div className="bg-surface-2 border border-surface-3 rounded-lg p-4">
          <div className="text-[10px] text-gray-500 uppercase tracking-wider">Traded</div>
          <div className="font-mono font-bold text-2xl mt-1 text-gray-100">
            {fmtInrPlain(a.totalTraded)}
          </div>
          <div className="text-[10.5px] text-gray-500 font-mono mt-1">
            Buy {fmtInrPlain(a.buyVal)} &middot; Sell {fmtInrPlain(a.sellVal)}
          </div>
        </div>
      </div>

      {/* Secondary row — 8 compact tiles */}
      <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2.5">
        <AStat label="Best Day"       value={a.bestDay ? fmtInrSigned(a.bestDay.pnl) : '—'}
               sub={a.bestDay?.date} tone="bull" />
        <AStat label="Worst Day"      value={a.worstDay ? fmtInrSigned(a.worstDay.pnl) : '—'}
               sub={a.worstDay?.date || 'No losing day yet'} tone={a.worstDay ? 'bear' : 'neutral'} />
        <AStat label="Avg/Day"        value={fmtInrSigned(a.avgDayPnl)} tone={a.avgDayPnl} />
        <AStat label="Avg Win"        value={a.avgWin == null ? '—' : fmtInrSigned(a.avgWin)} tone="bull" />
        <AStat label="Avg Loss"       value={a.avgLoss == null ? '—' : fmtInrSigned(a.avgLoss)} tone="bear" />
        <AStat label="Expectancy"     value={fmtInrSigned(a.expectancy)} tone={a.expectancy} />
        <AStat label="Profit Factor"  value={a.profitFactor == null ? '—' : a.profitFactor.toFixed(2)}
               tone={a.profitFactor == null ? 'neutral' : (a.profitFactor >= 1 ? 'bull' : 'bear')} />
        <AStat label="Streak"         value={streakLabel} valueClass={streakTone}
               sub={a.longestWin || a.longestLoss
                 ? `Best ${a.longestWin}W · ${a.longestLoss}L`
                 : undefined} />
      </div>

      {/* Equity curve */}
      <div className="bg-surface-2/40 border border-surface-3 rounded-lg p-3">
        <div className="text-[10px] text-gray-500 uppercase tracking-wider mb-2">
          Cumulative P&amp;L &middot; {periodLabel}
        </div>
        {curve.length === 0 ? (
          <div className="h-44 flex items-center justify-center text-sm text-gray-500 italic">
            No realized P&amp;L in this period yet.
          </div>
        ) : (
          <div className="h-44">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={curve} margin={{ top: 4, right: 10, left: 0, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                <XAxis dataKey="date" tick={{ fontSize: 10, fill: '#6b7280' }} stroke="rgba(255,255,255,0.08)" />
                <YAxis tick={{ fontSize: 10, fill: '#6b7280' }} stroke="rgba(255,255,255,0.08)" width={56}
                       tickFormatter={(v) => '\u20B9' + (v / 1000).toFixed(0) + 'k'} />
                <Tooltip contentStyle={{ background: '#121821', border: '1px solid #2a3449',
                                          borderRadius: 6, fontSize: 11 }}
                         labelStyle={{ color: '#94a3b8' }}
                         formatter={(v, name) => ['\u20B9' + Number(v).toLocaleString('en-IN'),
                                                  name === 'cum' ? 'Cumulative' : 'Day P&L']} />
                <ReferenceLine y={0} stroke="rgba(255,255,255,0.14)" />
                <Line type="monotone" dataKey="cum" stroke="#60a5fa" strokeWidth={2} dot={false} />
                <Line type="monotone" dataKey="pnl" stroke="#a78bfa" strokeWidth={1} dot={{ r: 2, fill: '#a78bfa' }} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </div>

      {/* Breakdown table across all periods */}
      <div>
        <div className="text-[10px] text-gray-500 uppercase tracking-wider mb-2">Breakdown across all periods</div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs font-mono min-w-[640px]">
            <thead className="text-[10px] text-gray-500 uppercase tracking-wider border-b border-surface-3">
              <tr>
                <th className="text-left px-2 py-1.5">Period</th>
                <th className="text-right px-2 py-1.5">Days</th>
                <th className="text-right px-2 py-1.5">Fills</th>
                <th className="text-right px-2 py-1.5">W / L days</th>
                <th className="text-right px-2 py-1.5">Win rate</th>
                <th className="text-right px-2 py-1.5">Best Day</th>
                <th className="text-right px-2 py-1.5">Worst Day</th>
                <th className="text-right px-2 py-1.5">Net P&amp;L</th>
              </tr>
            </thead>
            <tbody>
              {PERIOD_OPTIONS.map((p) => {
                const r = perPeriod[p.k];
                const wr = r.winRate == null ? null : Math.round(r.winRate);
                return (
                  <tr key={p.k} className={`border-b border-surface-3/60 hover:bg-surface-2/40 ${
                    period === p.k ? 'bg-brand-500/5' : ''}`}>
                    <td className={`px-2 py-1.5 ${period === p.k ? 'text-brand-200 font-semibold' : 'text-gray-300'}`}>{p.label}</td>
                    <td className="px-2 py-1.5 text-right text-gray-200">{r.days}</td>
                    <td className="px-2 py-1.5 text-right text-gray-200">{r.filled}</td>
                    <td className="px-2 py-1.5 text-right text-gray-400">
                      <span className="text-emerald-400">{r.winDays}</span>
                      {' / '}
                      <span className="text-red-400">{r.lossDays}</span>
                    </td>
                    <td className={`px-2 py-1.5 text-right ${wr == null ? 'text-gray-500' : wr >= 50 ? 'text-emerald-400' : 'text-red-400'}`}>
                      {wr == null ? '—' : `${wr}%`}
                    </td>
                    <td className="px-2 py-1.5 text-right text-emerald-400">
                      {r.bestDay ? fmtInrSigned(r.bestDay.pnl) : '—'}
                    </td>
                    <td className="px-2 py-1.5 text-right text-red-400">
                      {r.worstDay ? fmtInrSigned(r.worstDay.pnl) : '—'}
                    </td>
                    <td className={`px-2 py-1.5 text-right font-bold ${pnlTone(r.totalPnl)}`}>
                      {fmtInrSigned(r.totalPnl)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function AStat({ label, value, sub, tone, valueClass }) {
  let cls = valueClass;
  if (!cls) {
    if (typeof tone === 'number') cls = pnlTone(tone);
    else if (tone === 'bull') cls = 'text-emerald-400';
    else if (tone === 'bear') cls = 'text-red-400';
    else cls = 'text-gray-100';
  }
  return (
    <div className="bg-surface-2 border border-surface-3 rounded-lg px-3 py-2.5">
      <div className="text-[10px] text-gray-500 uppercase tracking-wider truncate">{label}</div>
      <div className={`font-mono font-bold text-base mt-0.5 leading-tight ${cls}`}>{value}</div>
      {sub && <div className="text-[10px] text-gray-500 font-mono mt-0.5 truncate">{sub}</div>}
    </div>
  );
}

function WinRateMeter({ winRate }) {
  if (winRate == null) {
    return <div className="mt-2 h-1.5 w-full bg-surface-3/60 rounded-full" />;
  }
  const colour = winRate >= 55 ? 'bg-emerald-500'
               : winRate >= 45 ? 'bg-brand-500' : 'bg-red-500';
  return (
    <div className="mt-2">
      <div className="h-1.5 w-full bg-surface-3/60 rounded-full overflow-hidden">
        <div className={`h-full ${colour} rounded-full transition-all duration-300`}
             style={{ width: `${Math.max(2, Math.min(100, winRate))}%` }} />
      </div>
      <div className="flex justify-between text-[9px] text-gray-600 mt-0.5 font-mono">
        <span>0</span><span>50</span><span>100</span>
      </div>
    </div>
  );
}
