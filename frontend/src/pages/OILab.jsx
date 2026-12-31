import React, { useCallback, useEffect, useState } from 'react';
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Activity, Bot, Zap } from 'lucide-react';
import { api } from '../api';
import { useAuth } from '../AuthContext';
import AutoTrade from '../components/oilab/AutoTrade';
import GapScoreORB from '../components/oilab/GapScoreORB';
import Scalper from '../components/oilab/Scalper';

const INDICES = [['NIFTY', 'NIFTY 50'], ['SENSEX', 'SENSEX'], ['BANKNIFTY', 'BANK NIFTY']];
const TABS = [['bias', 'Score Bias', Activity], ['auto', 'Auto Trade', Bot], ['scalper', 'Scalper', Zap], ['orb', 'Gap + Score + ORB', Zap]];

const num = (v, d = 2) => (v == null ? '—' : Number(v).toLocaleString('en-IN', { maximumFractionDigits: d }));
const signed = (v, d) => (v == null ? '—' : `${v > 0 ? '+' : ''}${Number(v).toFixed(d)}`);

function side(snap) {
  const label = (snap?.label || '').toLowerCase();
  return label.includes('bull') ? 'bull' : label.includes('bear') ? 'bear' : 'neutral';
}
const TINT = {
  bull: 'from-emerald-500/20 border-emerald-500/30',
  bear: 'from-red-500/20 border-red-500/30',
  neutral: 'from-gray-500/10 border-surface-3',
};
const INK = { bull: 'text-emerald-400', bear: 'text-red-400', neutral: 'text-gray-200' };

function IndexCard({ name, snap, error, selected, onClick }) {
  const s = side(snap);
  return (
    <button onClick={onClick} aria-pressed={selected}
            className={`text-left rounded-xl border bg-gradient-to-b to-transparent bg-surface-1 p-4 transition-all ${TINT[s]} ${selected ? 'ring-2 ring-brand-400' : 'hover:brightness-125'}`}>
      <div className="flex items-center justify-between">
        <span className="text-sm font-semibold text-white">{name}</span>
        <span className={`text-xs mono ${snap?.spot_change_pct < 0 ? 'text-red-400' : 'text-emerald-400'}`}>
          {snap?.spot_change_pct == null ? '' : `${signed(snap.spot_change_pct, 2)}%`}
        </span>
      </div>
      <p className="text-xl font-bold mono text-white mt-1">{num(snap?.spot)}</p>
      <div className="flex items-baseline gap-2 mt-3">
        <span className={`text-3xl font-black mono ${INK[s]}`}>{signed(snap?.score, 1)}</span>
        <span className={`text-xs font-semibold ${INK[s]}`}>{error || snap?.label || 'No score yet'}</span>
      </div>
      <p className="text-[11px] text-gray-500 mono mt-2">PCR {num(snap?.pcr_oi)} · Max pain {num(snap?.max_pain, 0)} · {snap?.dte ?? '—'}d to expiry</p>
    </button>
  );
}

function Tile({ label, value, sub }) {
  return (
    <div className="bg-surface-2 border border-surface-3 rounded-lg px-3 py-2.5">
      <div className="text-[10px] text-gray-500 uppercase tracking-wider">{label}</div>
      <div className="font-bold mono text-base text-gray-100 mt-0.5">{value}</div>
      {sub && <div className="text-[10px] text-gray-500">{sub}</div>}
    </div>
  );
}

function ScoreBias({ index, name, snap }) {
  const [bars, setBars] = useState([]);
  useEffect(() => {
    let live = true;
    setBars([]);
    const load = () => api.getScoreDay(index).then((r) => live && setBars(r.bars || [])).catch(() => {});
    load();
    const t = setInterval(load, 60000);
    return () => { live = false; clearInterval(t); };
  }, [index]);

  const score = snap?.score ?? 0;
  return (
    <div className="space-y-4">
      <div className="card">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-sm font-semibold text-white">Who is in control · {name}</h3>
          <span className="text-[11px] text-gray-500 mono">{snap?.trading_date} {snap?.time}</span>
        </div>
        <div className="flex items-baseline gap-3">
          <span className={`text-4xl font-black mono ${INK[side(snap)]}`}>{signed(snap?.score, 1)}</span>
          <span className={`text-sm font-semibold ${INK[side(snap)]}`}>{snap?.label || '—'}</span>
        </div>
        <div className="relative mt-4 h-2 rounded-full bg-gradient-to-r from-red-500 via-gray-500 to-emerald-500">
          {snap?.score != null && <div className="absolute -top-1 h-4 w-1 rounded bg-white shadow" style={{ left: `calc(${(Math.max(-100, Math.min(100, score)) + 100) / 2}% - 2px)` }} />}
        </div>
        <div className="flex justify-between text-[10px] text-gray-500 mono mt-1.5"><span>−100 bearish</span><span>0</span><span>bullish +100</span></div>
      </div>
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
        <Tile label="Spot" value={num(snap?.spot)} sub={snap?.spot_change_pct == null ? '' : `${signed(snap.spot_change_pct, 2)}%`} />
        <Tile label="PCR (OI)" value={num(snap?.pcr_oi)} />
        <Tile label="Max Pain" value={num(snap?.max_pain, 0)} />
        <Tile label="ATM Straddle" value={num(snap?.straddle)} />
        <Tile label="ATM IV" value={snap?.atm_iv == null ? '—' : `${num(snap.atm_iv, 1)}%`} />
        <Tile label="Expiry" value={snap?.expiry || '—'} sub={snap?.dte == null ? '' : `${snap.dte}d left`} />
      </div>
      <div className="card">
        <h3 className="text-sm font-semibold text-white mb-3">Bias tape <span className="text-[11px] text-gray-500 font-normal">score through the latest session</span></h3>
        <div className="h-64">
          {bars.length === 0 ? <p className="h-full flex items-center justify-center text-sm text-gray-500">No recorded session to show.</p> : (
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={bars} margin={{ top: 4, right: 10, left: -10, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" />
                <XAxis dataKey="time" tick={{ fontSize: 10, fill: 'var(--chart-axis)' }} minTickGap={40} stroke="var(--chart-grid)" />
                <YAxis domain={[-100, 100]} ticks={[-100, -50, 0, 50, 100]} tick={{ fontSize: 10, fill: 'var(--chart-axis)' }} stroke="var(--chart-grid)" />
                <Tooltip contentStyle={{ background: 'var(--chart-tooltip)', border: '1px solid var(--chart-grid)', color: 'var(--chart-tooltip-text)', fontSize: 11 }}
                         formatter={(v) => [signed(v, 1), 'Score']} />
                <ReferenceLine y={0} stroke="var(--chart-axis)" />
                <Line type="monotone" dataKey="score_close" stroke="#29a7ff" strokeWidth={2} dot={false} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>
    </div>
  );
}

export default function OILab() {
  const { user } = useAuth();
  const tabs = user.sections.includes('trading') ? TABS : TABS.slice(0, 1);
  const [index, setIndex] = useState('NIFTY');
  const [picked, setTab] = useState('bias');
  const tab = tabs.some(([id]) => id === picked) ? picked : 'bias';
  const [snaps, setSnaps] = useState({});
  const [errors, setErrors] = useState({});

  const load = useCallback(() => INDICES.forEach(([ix]) => api.getScore(ix)
    .then((d) => { setSnaps((s) => ({ ...s, [ix]: d })); setErrors((s) => ({ ...s, [ix]: null })); })
    .catch(() => setErrors((s) => ({ ...s, [ix]: 'QuantFlux unreachable' })))), []);
  useEffect(() => {
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, [load]);

  const name = INDICES.find(([ix]) => ix === index)[1];
  return (
    <div className="p-3 sm:p-6 space-y-5 max-w-[1400px] mx-auto">
      <div>
        <h1 className="text-xl sm:text-2xl font-bold text-white">OI Lab</h1>
        <p className="text-sm text-gray-500 mt-0.5">Live bias score per index, from QuantFlux</p>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        {INDICES.map(([ix, label]) => (
          <IndexCard key={ix} name={label} snap={snaps[ix]} error={errors[ix]} selected={ix === index} onClick={() => setIndex(ix)} />
        ))}
      </div>
      <div className="flex gap-1 border-b border-surface-3 overflow-x-auto overflow-y-hidden" role="tablist">
        {tabs.map(([id, label, Icon]) => (
          <button key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}
                  className={`flex items-center gap-2 px-4 py-2.5 text-sm font-medium whitespace-nowrap border-b-2 -mb-px ${
                    tab === id ? 'text-brand-400 border-brand-400' : 'text-gray-400 border-transparent hover:text-white'}`}>
            <Icon className="w-4 h-4" />{label}
          </button>
        ))}
      </div>
      {tab === 'bias' && <ScoreBias index={index} name={name} snap={snaps[index]} />}
      {tab === 'auto' && <AutoTrade active />}
      {tab === 'scalper' && <Scalper active />}
      {tab === 'orb' && <GapScoreORB />}
    </div>
  );
}
