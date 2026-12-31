import React, { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, BarChart3, Clock, LogIn, ShoppingCart, Target, Wallet, Activity } from 'lucide-react';
import { api, openZerodhaLogin } from '../api';
import AnalyticsOverview from '../components/AnalyticsOverview';
import { DashboardSkeleton } from '../components/ErrorBoundary';

const INR = (v, decimals = 0) =>
  Math.abs(v).toLocaleString('en-IN', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
const plain = (v) => (v == null ? '—' : `${v < 0 ? '−' : ''}₹${INR(v)}`);
const signed = (v) => (v == null ? '—' : `${v > 0 ? '+' : v < 0 ? '−' : ''}₹${INR(v, 2)}`);
const tone = (v) => (v == null || v === 0 ? 'text-white' : v > 0 ? 'text-green-400' : 'text-red-400');

const ICON_TONE = { brand: 'text-brand-400', green: 'text-green-400', red: 'text-red-400', blue: 'text-blue-400' };

function MetricCard({ icon: Icon, label, value, sub, color = 'brand', valueClass = 'text-white' }) {
  return (
    <div className="bg-surface-1 border border-surface-3 rounded-xl p-4">
      <div className="flex items-center gap-2 mb-2.5">
        <Icon className={`w-4 h-4 ${ICON_TONE[color]}`} />
        <span className="text-[11px] text-gray-500 uppercase tracking-wider font-medium">{label}</span>
      </div>
      <p className={`text-xl font-bold mono ${valueClass}`}>{value}</p>
      <p className="text-[10px] text-gray-500 mt-1">{sub}</p>
    </div>
  );
}

function Clockline() {
  const [time, setTime] = useState(new Date());
  useEffect(() => {
    const t = setInterval(() => setTime(new Date()), 1000);
    return () => clearInterval(t);
  }, []);
  return (
    <p className="text-sm text-gray-500 mt-0.5 flex items-center gap-2">
      <Clock className="w-3.5 h-3.5" />
      <span className="mono">{time.toLocaleTimeString('en-IN', { hour12: false })}</span>
      <span className="text-gray-700">·</span>
      {time.toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' })}
    </p>
  );
}

function Positions({ rows }) {
  const ordered = [...rows].sort((a, b) => (b.quantity !== 0) - (a.quantity !== 0));
  return (
    <div className="bg-surface-1 border border-surface-3 rounded-xl p-4">
      <div className="flex items-center gap-2 mb-3">
        <Target className="w-4 h-4 text-blue-400" />
        <h3 className="text-sm font-semibold text-white">Positions</h3>
        <span className="text-[10px] text-gray-500">open and closed today, from Zerodha</span>
      </div>
      {ordered.length === 0 ? (
        <p className="text-sm text-gray-500 py-3 text-center">No positions today.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs font-mono min-w-[600px]">
            <thead className="text-[10px] text-gray-500 uppercase tracking-wider border-b border-surface-3">
              <tr>
                <th className="text-left px-2 py-1.5">Symbol</th>
                <th className="text-left px-2 py-1.5">Product</th>
                {['Qty', 'Avg', 'LTP', 'P&L'].map((h) => <th key={h} className="text-right px-2 py-1.5">{h}</th>)}
              </tr>
            </thead>
            <tbody>
              {ordered.map((p) => (
                <tr key={`${p.exchange}:${p.tradingsymbol}:${p.product}`}
                    className={`border-b border-surface-3/60 hover:bg-surface-2/40 ${p.quantity === 0 ? 'opacity-60' : ''}`}>
                  <td className="px-2 py-1.5 text-gray-200">{p.tradingsymbol}</td>
                  <td className="px-2 py-1.5 text-gray-400">{p.product}</td>
                  <td className="px-2 py-1.5 text-right text-gray-200">{p.quantity || 'closed'}</td>
                  <td className="px-2 py-1.5 text-right text-gray-400">{p.average_price.toFixed(2)}</td>
                  <td className="px-2 py-1.5 text-right text-gray-200">{p.last_price.toFixed(2)}</td>
                  <td className={`px-2 py-1.5 text-right font-bold ${tone(p.pnl)}`}>{signed(p.pnl)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export default function Dashboard() {
  const [summary, setSummary] = useState(null);
  const [engines, setEngines] = useState(null);
  const [alerts, setAlerts] = useState([]);
  const [history, setHistory] = useState([]);
  const [error, setError] = useState(null);

  const loadSummary = useCallback(() => Promise.all([
    api.getSummary().then((s) => { setSummary(s); setError(null); }).catch((e) => setError(e.message)),
    api.getEngines().then((r) => { setEngines(r.engines); setAlerts(r.alerts || []); }).catch(() => {}),
  ]), []);
  const loadHistory = useCallback(() => api.getTradeHistory().then(setHistory).catch((e) => setError(e.message)), []);

  const marketOpen = summary?.market_status === 'OPEN';
  useEffect(() => {
    loadSummary();
    const t = setInterval(loadSummary, marketOpen ? 5000 : 30000);
    return () => clearInterval(t);
  }, [loadSummary, marketOpen]);
  useEffect(() => {
    loadHistory();
    const t = setInterval(loadHistory, 60000);
    return () => clearInterval(t);
  }, [loadHistory]);
  useEffect(() => {
    const reload = () => { loadSummary(); loadHistory(); };
    window.addEventListener('zerodha_connected', reload);
    window.addEventListener('zerodha_disconnected', reload);
    return () => {
      window.removeEventListener('zerodha_connected', reload);
      window.removeEventListener('zerodha_disconnected', reload);
    };
  }, [loadSummary, loadHistory]);

  if (!summary && !error) return <DashboardSkeleton />;

  const s = summary || {};
  const paper = s.paper_trade || !s.trading_enabled;
  const active = (engines || []).filter((e) => e.running);
  const live = active.flatMap((e) => e.live.map((ix) => `${e.name} ${ix}`));

  return (
    <div className="p-3 sm:p-6 space-y-5 max-w-[1400px] mx-auto">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-xl sm:text-2xl font-bold text-white tracking-tight">Dashboard</h1>
          <Clockline />
        </div>
        <div className="flex items-center gap-2.5">
          <div className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs font-medium ${
            marketOpen ? 'border-green-500/30 bg-green-500/10 text-green-400' : 'border-surface-3 bg-surface-2 text-gray-400'}`}>
            <div className={`w-1.5 h-1.5 rounded-full ${marketOpen ? 'bg-green-400 animate-pulse' : 'bg-gray-500'}`} />
            {marketOpen ? 'Market Open' : 'Market Closed'}
          </div>
          <div title="Mode for bravo's own engines" className={`px-3 py-1.5 rounded-lg text-xs font-bold tracking-wide border ${
            paper ? 'bg-yellow-500/10 text-yellow-400 border-yellow-500/20' : 'bg-green-500/10 text-green-400 border-green-500/20'}`}>
            {paper ? 'PAPER' : 'LIVE'}
          </div>
        </div>
      </div>

      {summary && !s.connected && (
        <div className="flex items-center gap-3 flex-wrap rounded-xl border border-yellow-500/30 bg-yellow-500/10 px-4 py-3">
          <AlertTriangle className="w-4 h-4 text-yellow-400 shrink-0" />
          <p className="text-sm text-gray-200 flex-1">
            {s.session_expired ? 'Your Zerodha session has expired.' : 'Zerodha is not connected today.'} Connect to see funds, P&L and positions.
          </p>
          <button onClick={openZerodhaLogin} className="btn-primary text-xs flex items-center gap-2">
            <LogIn className="w-3.5 h-3.5" />Connect Zerodha
          </button>
        </div>
      )}
      {alerts.map((a) => (
        <div key={a} role="alert" className="flex items-start gap-2 rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-sm text-red-400">
          <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" />{a}
        </div>
      ))}
      {(error || s.warnings?.length > 0) && (
        <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-xs text-red-300">
          Some data could not be loaded: {[error, ...(s.warnings || [])].filter(Boolean).join(' · ')}
        </div>
      )}

      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
        <MetricCard icon={Wallet} label="Margin" value={plain(s.account?.available)} sub={`Used: ${plain(s.account?.used)}`} />
        <MetricCard icon={BarChart3} label="Day P&L" value={signed(s.total_pnl)} valueClass={tone(s.total_pnl)}
                    color={s.total_pnl < 0 ? 'red' : 'green'} sub="All positions, incl. closed" />
        <MetricCard icon={Target} label="Positions" value={s.positions_count ?? '—'} color="blue" sub="Open right now" />
        <MetricCard icon={ShoppingCart} label="Orders" value={s.orders_today ?? '—'} sub="Completed today" />
        <MetricCard icon={Activity} label="Engines" value={engines ? `${active.length} / ${engines.length}` : '—'} color="green"
                    sub={live.length ? `Set to live: ${live.join(', ')}` : 'All on paper'} />
      </div>

      {s.positions && <Positions rows={s.positions} />}

      <AnalyticsOverview history={history} />
    </div>
  );
}
