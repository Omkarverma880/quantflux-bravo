import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle, ChevronDown, ChevronRight, Loader2, OctagonX, Play, ShieldAlert, XCircle } from 'lucide-react';
import { api, openZerodhaLogin } from '../api';
import { useToast } from '../ToastContext';
import { Empty, Section, Stat, fmtInt, fmtNum, fmtRupee, fmtSignedPct, isNum, tone } from '../components/oilab/ui';

const IDX = ['NIFTY', 'SENSEX'];
const TABS = [['desk', 'Desk'], ['settings', 'Settings'], ['history', 'History'], ['log', 'Activity log']];
const REASON = {
  STOP: 'Stop', TARGET: 'Target', SCHEDULED: 'Next-day exit', EXPIRY: 'Expiry exit', MANUAL: 'Emergency exit',
  NO_STOP: 'No stop possible', EXTERNAL: 'Closed in Kite', EXPIRED: 'Expired',
};

const dt = (s) => (s ? `${s.slice(8, 10)}/${s.slice(5, 7)} ${s.slice(11, 16)}` : '—');
const day = (s) => (s ? new Date(`${s.slice(0, 10)}T00:00`).toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' }) : '—');
const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
const minutes = (s) => { const [h, m] = s.split(':').map(Number); return h * 60 + m; };

function Pill({ kind = 'plain', children, title }) {
  const cls = {
    good: 'bg-emerald-500/15 text-emerald-400', bad: 'bg-red-500/15 text-red-400', warn: 'bg-amber-500/15 text-amber-400',
    info: 'bg-sky-500/15 text-sky-400', plain: 'bg-surface-3 text-gray-300',
  }[kind];
  return <span title={title} className={`inline-block px-1.5 py-0.5 rounded text-[10.5px] font-semibold whitespace-nowrap ${cls}`}>{children}</span>;
}
const Mode = ({ mode }) => <Pill kind={mode === 'live' ? 'bad' : 'plain'}>{mode === 'live' ? '● LIVE' : 'PAPER'}</Pill>;

function Switch({ on, onChange, label, disabled }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled} onClick={() => onChange(!on)}
      className={`relative w-10 h-5 rounded-full transition-colors shrink-0 disabled:opacity-50 ${on ? 'bg-brand-500' : 'bg-surface-3'}`}>
      <span className={`absolute top-0.5 left-0.5 w-4 h-4 rounded-full bg-white shadow transition-transform ${on ? 'translate-x-5' : ''}`} />
    </button>
  );
}

function Confirm({ title, children, word, action, danger, onConfirm, onClose }) {
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const esc = (e) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', esc);
    return () => window.removeEventListener('keydown', esc);
  }, [onClose]);
  const go = async () => { setBusy(true); await onConfirm(typed); setBusy(false); };
  return createPortal(
    <div className="fixed inset-0 z-[60] bg-black/60 flex items-center justify-center p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={title} className="card w-full max-w-md space-y-3" onClick={(e) => e.stopPropagation()}>
        <h2 className="text-base font-semibold text-white">{title}</h2>
        <div className="text-[13px] text-gray-300 space-y-2">{children}</div>
        {word && (
          <label className="block text-[12px] text-gray-400">Type {word} to confirm
            <input autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} className="input-field w-full mt-1" />
          </label>
        )}
        <div className="flex justify-end gap-2 pt-1">
          <button onClick={onClose} className="btn-secondary !py-2 text-[13px]">Cancel</button>
          <button onClick={go} disabled={busy || (word && typed.trim().toUpperCase() !== word)}
            className={`${danger ? 'btn-danger' : 'btn-primary'} text-[13px] disabled:opacity-40`}>{action}</button>
        </div>
      </div>
    </div>, document.body);
}

/* ── desk ── */
const STATUS_KIND = {
  Holding: 'info', Buying: 'warn', Selling: 'warn', Watching: 'good', Closed: 'plain', Skipped: 'plain',
  'Buy failed': 'bad', 'No live price': 'bad', 'Triggered, live orders blocked': 'bad', 'Entries stopped': 'warn', 'Triggered, entries stopped': 'warn',
};

function SideCard({ s, cfg }) {
  const sel = s.selection;
  const locked = sel?.status === 'LOCKED';
  const progress = locked && isNum(s.ltp)
    ? Math.max(0, Math.min(100, ((s.ltp - sel.reference_premium) / (sel.trigger_price - sel.reference_premium)) * 100)) : 0;
  return (
    <div className="rounded-lg border border-surface-3 bg-surface-2/50 p-3 min-w-0">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[13px] font-semibold text-gray-100">
          {locked ? `${fmtInt(sel.strike)} ${s.side}` : s.side}
          {locked && <span className="ml-2 text-[11px] font-normal text-gray-500">expires {day(sel.expiry)}</span>}
        </span>
        <Pill kind={STATUS_KIND[s.status] || 'plain'}>{s.status}</Pill>
      </div>
      {!locked ? (
        <p className="text-[12px] text-gray-500 mt-2">
          {sel?.reason || `The ${s.side === 'CE' ? 'call' : 'put'} closest to ₹${cfg.premium_preferred} is locked at ${hhmm(cfg.select_at)}.`}
        </p>
      ) : (
        <>
          <div className="flex items-baseline gap-2 mt-2">
            <span className={`mono text-2xl font-bold ${s.stale ? 'text-gray-500' : 'text-white'}`}>{fmtNum(s.ltp)}</span>
            <span className={`mono text-[13px] ${tone(s.change_pct)}`}>{fmtSignedPct(s.change_pct, 1)}</span>
            {s.stale && <Pill kind="warn">stale price</Pill>}
          </div>
          <div className="mt-2 h-1.5 rounded-full bg-surface-3 overflow-hidden" title="From the 09:20 premium to the entry trigger">
            <div className="h-full rounded-full bg-brand-500" style={{ width: `${progress}%` }} />
          </div>
          <div className="flex justify-between text-[11px] text-gray-500 mt-1 mono">
            <span>Reference {fmtNum(sel.reference_premium)}</span><span>Buys at {fmtNum(sel.trigger_price)}</span>
          </div>
        </>
      )}
    </div>
  );
}

function IndexCard({ ix, d, ask }) {
  const c = d.config.indices[ix];
  const live = c.mode === 'live';
  const lot = d.sides.find((s) => s.index === ix && s.selection?.lot_size)?.selection.lot_size;
  return (
    <Section title={ix} right={(
      <div className="flex items-center gap-2">
        {!c.enabled && <Pill>Off</Pill>}
        <span className="text-[11px] text-gray-500">{c.lots} lot{c.lots > 1 ? 's' : ''}{lot ? ` · ${c.lots * lot} qty` : ''}</span>
        <Mode mode={c.mode} />
        <button onClick={() => ask({ type: 'mode', index: ix, mode: live ? 'paper' : 'live' })}
          className={`${live ? 'btn-secondary' : 'btn-primary'} !py-1 !px-2.5 text-[11.5px]`}>{live ? 'Switch to paper' : 'Go live'}</button>
      </div>
    )}>
      <div className="grid sm:grid-cols-2 gap-3">
        {d.sides.filter((s) => s.index === ix).map((s) => <SideCard key={s.side} s={s} cfg={d.config} />)}
      </div>
    </Section>
  );
}

function gttLabel(t) {
  const g = t.gtts[t.gtts.length - 1];
  if (!g) return <Pill kind={t.state === 'OPEN' ? 'bad' : 'plain'}>none</Pill>;
  const kind = { ACTIVE: 'good', SIMULATED: 'plain', FAILED: 'bad', GONE: 'bad', PLACING: 'warn', TRIGGERED: 'warn' }[g.status] || 'plain';
  return <><Pill kind={kind}>{g.status.toLowerCase()}</Pill><div className="text-gray-500 mt-0.5">{g.gtt_id || ''}</div></>;
}

function TradeDetail({ t }) {
  const [log, setLog] = useState(null);
  useEffect(() => { api.pulseLog(t.id).then((r) => setLog(r.log)).catch(() => setLog([])); }, [t.id, t.state]);
  return (
    <div className="grid lg:grid-cols-2 gap-4 p-3 bg-surface-2/40 text-[11.5px]">
      <div>
        <div className="text-gray-500 mb-1">Orders</div>
        {t.orders.length === 0 && <div className="text-gray-500">None</div>}
        {t.orders.map((o) => (
          <div key={o.id} className="mono py-1 border-b border-surface-3/50">
            {dt(o.placed_at)} · {o.purpose === 'ENTRY' ? 'BUY' : o.purpose === 'GTT' ? 'SELL (GTT)' : 'SELL'} {o.filled}/{o.qty} @ {fmtNum(o.avg_price)} · {o.status.toLowerCase()}
            <div className="text-gray-500 break-all">order {o.order_id || 'not confirmed'} · tag {o.tag}{o.message ? ` · ${o.message}` : ''}</div>
          </div>
        ))}
        <div className="text-gray-500 mt-3 mb-1">GTTs</div>
        {t.gtts.map((g) => (
          <div key={g.id} className="mono py-1 border-b border-surface-3/50">
            {dt(g.placed_at)} · {g.kind === 'oco' ? 'stop + target' : 'stop'} {fmtNum(g.stop_price)}{g.target_price ? ` / ${fmtNum(g.target_price)}` : ''} × {g.qty} · {g.status.toLowerCase()}
            <div className="text-gray-500">GTT {g.gtt_id || 'not confirmed'}{g.message ? ` · ${g.message}` : ''}</div>
          </div>
        ))}
      </div>
      <div>
        <div className="text-gray-500 mb-1">Activity</div>
        <LogRows rows={log} />
      </div>
    </div>
  );
}

function Trades({ rows, ask, finished }) {
  const [open, setOpen] = useState(null);
  const heads = finished
    ? ['', 'Contract', 'Date', 'Qty', 'Bought', 'Sold', 'Exit', 'Charges', 'Net P&L']
    : ['', 'Contract', 'Qty', 'Bought', 'Premium', 'P&L', 'Stop', 'Target', 'GTT', 'Exits at', ''];
  const num = 'px-2 py-2 text-right mono whitespace-nowrap';
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[12px] min-w-[860px]">
        <thead className="text-[10.5px] text-gray-500 border-b border-surface-3">
          <tr>{heads.map((h, i) => <th key={i} className={`px-2 py-1.5 font-medium ${i > (finished ? 2 : 1) && h && h !== 'GTT' && h !== 'Exit' && h !== 'Exits at' ? 'text-right' : 'text-left'}`}>{h}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((t) => (
            <React.Fragment key={t.id}>
              <tr className="border-b border-surface-3/50 align-top">
                <td className="py-2 pl-1 w-6">
                  <button aria-label="Details" aria-expanded={open === t.id} onClick={() => setOpen(open === t.id ? null : t.id)} className="text-gray-500 hover:text-white">
                    {open === t.id ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
                  </button>
                </td>
                <td className="px-2 py-2 whitespace-nowrap">
                  <div className="font-semibold text-gray-100">{t.index_key} {fmtInt(t.strike)} {t.side} <Mode mode={t.mode} /></div>
                  <div className="text-[11px] text-gray-500">expires {day(t.expiry)}{t.overnight ? ' · carried overnight' : ''}</div>
                </td>
                {finished ? (
                  <>
                    <td className="px-2 py-2 whitespace-nowrap text-gray-400">{day(t.trade_date)}</td>
                    <td className={num}>{fmtInt(t.qty)}</td>
                    <td className={num}>{fmtNum(t.entry_price)}</td>
                    <td className={num}>{fmtNum(t.exit_price)}</td>
                    <td className="px-2 py-2 whitespace-nowrap">{t.state === 'FAILED' ? <Pill kind="bad">Buy failed</Pill> : <>{REASON[t.exit_reason]}<div className="text-[11px] text-gray-500 mono">{dt(t.exit_time)}</div></>}</td>
                    <td className={num}>{fmtNum(t.charges)}</td>
                    <td className={`${num} font-semibold ${tone(t.net_pnl)}`}>{fmtRupee(t.net_pnl)}</td>
                  </>
                ) : (
                  <>
                    <td className={num}>{fmtInt(t.qty)}</td>
                    <td className={num}>{fmtNum(t.entry_price)}<div className="text-[11px] text-gray-500">{dt(t.entry_time)}</div></td>
                    <td className={num}>{fmtNum(t.ltp)}</td>
                    <td className={`${num} font-semibold ${tone(t.unrealised)}`}>{fmtRupee(t.unrealised)}</td>
                    <td className={`${num} text-red-400`}>{fmtNum(t.stop_price)}</td>
                    <td className={num}>{t.target_price ? <span className="text-emerald-400">{fmtNum(t.target_price)}</span> : <span className="text-gray-500">off</span>}</td>
                    <td className="px-2 py-2 mono text-[11px]">{gttLabel(t)}</td>
                    <td className="px-2 py-2 whitespace-nowrap mono">{dt(t.exit_due)}</td>
                    <td className="px-2 py-2 text-right">
                      {t.state === 'EXITING' ? <Pill kind="warn">Selling: {REASON[t.exit_reason]}</Pill> : (
                        <button onClick={() => ask({ type: 'exit', trade: t })} className="btn-secondary !py-1 !px-2 text-[11.5px] inline-flex items-center gap-1 whitespace-nowrap">
                          <XCircle className="w-3 h-3" />Sell now
                        </button>
                      )}
                    </td>
                  </>
                )}
              </tr>
              {t.attention && (
                <tr className="bg-amber-500/10"><td /><td colSpan={heads.length - 1} className="px-2 py-1.5 text-[12px] text-amber-400">
                  {t.attention} <button onClick={() => ask({ type: 'ack', trade: t })} className="underline ml-1">Dismiss</button>
                </td></tr>
              )}
              {open === t.id && <tr><td colSpan={heads.length} className="p-0"><TradeDetail t={t} /></td></tr>}
            </React.Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Health({ d }) {
  const e = d.engine;
  const item = (label, ok, text, why) => (
    <div className="flex items-center gap-2 text-[12px]" title={why}>
      <span className={`w-2 h-2 rounded-full shrink-0 ${ok ? 'bg-emerald-400' : ok === null ? 'bg-gray-500' : 'bg-red-400'}`} />
      <span className="text-gray-500">{label}</span><span className="text-gray-200">{text}</span>
    </div>
  );
  const open = d.market.open;
  const feed = { connected: 'Streaming', connecting: 'Connecting', reconnecting: 'Reconnecting', dead: 'Down, using quotes', off: 'Idle' }[e.feed];
  return (
    <div className="flex flex-wrap gap-x-6 gap-y-2 card !px-4 !py-3">
      {item('Market', open || null, open ? 'Open' : d.market.trading_day ? 'Closed' : 'Closed today')}
      {item('Zerodha', d.broker_connected, d.broker_connected ? 'Connected' : 'Not connected')}
      {item('Engine', open ? e.ok : null, !open ? 'Waiting for the market' : e.ok ? 'Running' : e.errors.length ? `Errors: ${e.errors.join(', ')}` : 'Not running')}
      {item('Live prices', open && e.feed !== 'off' ? e.feed === 'connected' : null, e.quotes_error ? `${feed}, quotes failing` : feed)}
      {item('New entries', !d.config.entries_stopped, d.config.entries_stopped ? 'Stopped' : 'On')}
      {item('Live orders', d.live_blocked ? null : true, d.live_blocked ? 'Off for the app' : 'Allowed', d.live_blocked)}
    </div>
  );
}

function Desk({ d, ask }) {
  const usesLive = IDX.some((ix) => d.config.indices[ix].mode === 'live') || d.pnl.live.realised || d.pnl.live.unrealised;
  const pnl = usesLive ? [['Live', d.pnl.live], ['Paper', d.pnl.paper]] : [['Paper', d.pnl.paper]];
  return (
    <div className="space-y-4">
      <div className="grid xl:grid-cols-2 gap-4">{IDX.map((ix) => <IndexCard key={ix} ix={ix} d={d} ask={ask} />)}</div>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
        {pnl.map(([label, p]) => (
          <React.Fragment key={label}>
            <Stat label={`${label} P&L today`} value={fmtRupee(p.realised)} valueClass={tone(p.realised)} sub="closed trades, after charges" />
            <Stat label={`${label} open P&L`} value={fmtRupee(p.unrealised)} valueClass={tone(p.unrealised)} sub="before charges" />
          </React.Fragment>
        ))}
        {!usesLive && <Stat label="Next exit" value={d.next_exit ? dt(d.next_exit) : 'None'} sub={d.next_exit ? '' : `next trading day ${day(d.market.next_day)}`} />}
        {!usesLive && <Stat label="Target" value={d.config.target_on ? `+${d.config.target_pct}%` : 'Off'} sub={`stop −${d.config.stop_pct}%, always on`} />}
      </div>
      <Section title={`Open positions (${d.positions.length})${d.next_exit ? ` · next exit ${dt(d.next_exit)}` : ''}`} right={d.positions.length > 0 && (
        <button onClick={() => ask({ type: 'exitAll' })} className="btn-danger !py-1 !px-2.5 text-[11.5px] inline-flex items-center gap-1"><XCircle className="w-3.5 h-3.5" />Sell everything</button>
      )}>
        {d.positions.length ? <Trades rows={d.positions} ask={ask} /> : <Empty>No open positions.</Empty>}
      </Section>
      {d.finished.length > 0 && <Section title="Finished today"><Trades rows={d.finished} ask={ask} finished /></Section>}
    </div>
  );
}

/* ── settings ── */
function Row({ label, help, children }) {
  return (
    <div className="flex items-center justify-between gap-4 py-2.5 border-b border-surface-3/50 last:border-0">
      <div className="min-w-0"><div className="text-[13px] text-gray-200">{label}</div>{help && <div className="text-[11.5px] text-gray-500">{help}</div>}</div>
      <div className="flex items-center gap-1.5 shrink-0">{children}</div>
    </div>
  );
}

function SettingsForm({ d, save }) {
  const saved = JSON.stringify(d.config);
  const [f, setF] = useState(d.config);
  const base = useRef(saved);
  const [busy, setBusy] = useState(false);
  // follow the saved settings only while nothing is being edited
  useEffect(() => {
    setF((cur) => (JSON.stringify(cur) === base.current ? JSON.parse(saved) : cur));
    base.current = saved;
  }, [saved]);
  const dirty = JSON.stringify(f) !== saved;
  const set = (k, v) => setF((c) => ({ ...c, [k]: v }));
  const setIx = (ix, k, v) => setF((c) => ({ ...c, indices: { ...c.indices, [ix]: { ...c.indices[ix], [k]: v } } }));
  const number = (k, unit, step = 1) => (
    <>
      <input type="number" aria-label={k} value={f[k]} min={d.limits[k][0]} max={d.limits[k][1]} step={step}
        onChange={(e) => set(k, e.target.value === '' ? '' : Number(e.target.value))} className="input-field !py-1.5 !px-2 w-20 text-right mono" />
      <span className="text-[12px] text-gray-500 w-6">{unit}</span>
    </>
  );
  const clock = (k) => (
    <input type="time" aria-label={k} value={hhmm(f[k])} onChange={(e) => e.target.value && set(k, minutes(e.target.value))} className="input-field !py-1.5 !px-2 mono" />
  );
  const submit = async () => {
    setBusy(true);
    const { entries_stopped, indices, ...rest } = f;
    const ok = await save({ ...rest, indices: Object.fromEntries(IDX.map((ix) => [ix, { enabled: indices[ix].enabled, lots: indices[ix].lots }])) });
    if (ok) { setF(ok); base.current = JSON.stringify(ok); }
    setBusy(false);
  };
  return (
    <div className="space-y-4">
      <div className="grid lg:grid-cols-2 gap-4 items-start">
        <Section title="Indices and size">
          {IDX.map((ix) => (
            <Row key={ix} label={ix} help={`Up to ${d.max_lots} lots. The lot size comes from the exchange.`}>
              <input type="number" aria-label={`${ix} lots`} min={1} max={d.max_lots} value={f.indices[ix].lots}
                onChange={(e) => setIx(ix, 'lots', e.target.value === '' ? '' : Number(e.target.value))} className="input-field !py-1.5 !px-2 w-16 text-right mono" />
              <span className="text-[12px] text-gray-500 mr-2">lots</span>
              <Switch label={`${ix} enabled`} on={f.indices[ix].enabled} onChange={(v) => setIx(ix, 'enabled', v)} />
            </Row>
          ))}
        </Section>
        <Section title="Exits">
          <Row label="Stop loss" help="Below the average buy price. Always on.">{number('stop_pct', '%')}</Row>
          <Row label="Target" help={f.target_on ? 'Above the average buy price.' : 'Off: held until the stop or the next-day exit.'}>
            {f.target_on && number('target_pct', '%')}<Switch label="Target" on={f.target_on} onChange={(v) => set('target_on', v)} />
          </Row>
          {f.target_on && (
            <Row label="Overnight" help="Holding on always ends on expiry day.">
              <select aria-label="Overnight exit mode" value={f.exit_mode} onChange={(e) => set('exit_mode', e.target.value)} className="input-field !py-1.5 !px-2">
                <option value="next_day">Sell at {hhmm(f.exit_at)} next trading day</option>
                <option value="hold">Hold until target, stop or expiry</option>
              </select>
            </Row>
          )}
          <Row label="Next-day exit time">{clock('exit_at')}</Row>
          <Row label="Expiry-day exit time" help="For positions held until expiry.">{clock('expiry_exit_at')}</Row>
          <Row label="GTT limit below trigger" help="Room for the stop order to fill in a fast fall.">{number('stop_limit_pct', '%')}</Row>
        </Section>
        <Section title="Selection">
          <Row label="Selection time" help="Zerodha must be connected before this.">{clock('select_at')}</Row>
          <Row label="Latest delay" help="Later than this, nothing is selected that day.">{number('select_grace_min', 'min')}</Row>
          <Row label="Lowest premium">{number('premium_min', '₹', 0.5)}</Row>
          <Row label="Preferred premium">{number('premium_preferred', '₹', 0.5)}</Row>
          <Row label="Highest premium">{number('premium_max', '₹', 0.5)}</Row>
        </Section>
        <Section title="Entry">
          <Row label="Entry trigger" help="Rise from the reference premium.">{number('trigger_pct', '%')}</Row>
          <Row label="No entries after">{clock('entry_until')}</Row>
          <Row label="Cancel an unfilled buy after">{number('fill_timeout_s', 's')}</Row>
          <Row label="Buy attempts" help="Only when nothing was bought.">{number('max_entry_attempts', '')}</Row>
          <Row label="Paper slippage" help="Applied to each paper buy and sell.">{number('paper_slippage_pct', '%', 0.1)}</Row>
        </Section>
      </div>
      <div className="flex items-center justify-end gap-3 flex-wrap">
        <span className="text-[12px] text-gray-500">Open positions keep the stop, target and exit time they started with.</span>
        <button disabled={!dirty || busy} onClick={() => setF(JSON.parse(saved))} className="btn-secondary !py-2 text-[13px] disabled:opacity-40">Discard</button>
        <button disabled={!dirty || busy} onClick={submit} className="btn-primary text-[13px] disabled:opacity-40">Save settings</button>
      </div>
    </div>
  );
}

/* ── log ── */
function LogRows({ rows }) {
  if (!rows) return <Loader2 className="w-4 h-4 animate-spin text-gray-500" />;
  if (!rows.length) return <Empty>Nothing recorded yet.</Empty>;
  return rows.map((r) => (
    <div key={r.id} className="flex flex-wrap gap-x-3 py-1 border-b border-surface-3/50 text-[11.5px] mono">
      <span className="text-gray-500">{dt(r.at)}:{r.at.slice(17, 19)}</span>
      <span className={r.level === 'alert' ? 'text-amber-400' : 'text-gray-200'}>{r.event.replaceAll('_', ' ').toLowerCase()}</span>
      <span className="text-gray-500 break-all">{Object.entries(r.detail || {}).filter(([, v]) => v !== null)
        .map(([k, v]) => `${k} ${typeof v === 'object' ? JSON.stringify(v) : v}`).join(' · ')}</span>
    </div>
  ));
}

function Loaded({ load, children }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => { load().then(setData).catch((e) => setError(e.message)); }, [load]);
  if (error) return <Empty>{error}</Empty>;
  return data ? children(data) : <Empty>Loading…</Empty>;
}
const loadHistory = () => api.pulseHistory();
const loadLog = () => api.pulseLog();

export default function PremiumPulse() {
  const toast = useToast();
  const [d, setD] = useState(null);
  const [error, setError] = useState('');
  const [tab, setTab] = useState('desk');
  const [dialog, setDialog] = useState(null);

  const load = useCallback(() => api.pulseDesk().then((r) => { setD(r); setError(''); }).catch((e) => setError(e.message)), []);
  const open = d?.market.open;
  useEffect(() => {
    load();
    const t = setInterval(load, open ? 2000 : 15000);
    return () => clearInterval(t);
  }, [load, open]);

  const act = async (call, done) => {
    try {
      const r = await call();
      if (done) toast.success(done);
      await load();
      return r;
    } catch (e) { toast.error(e.message); return null; }
  };
  const close = () => setDialog(null);
  const ask = (x) => (x.type === 'ack' ? act(() => api.pulseAck(x.trade.id)) : setDialog(x));
  const finish = async (call, done) => { if (await act(call, done)) close(); };

  if (!d) return <div className="p-6"><Empty>{error || 'Loading the desk…'}</Empty></div>;
  const stopped = d.config.entries_stopped;
  const cfg = d.config;
  return (
    <div className="p-3 sm:p-6 space-y-4 max-w-[1400px] mx-auto">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div>
          <h1 className="text-xl sm:text-2xl font-bold text-white">Premium Pulse BTST</h1>
          <p className="text-sm text-gray-500 mt-0.5">
            Locks a call and a put at {hhmm(cfg.select_at)}, buys on a {cfg.trigger_pct}% rise, sells at {hhmm(cfg.exit_at)} the next trading day
          </p>
        </div>
        {stopped ? (
          <button onClick={() => act(() => api.pulseEntries(false), 'New entries are on')} className="btn-primary text-[13px] inline-flex items-center gap-2"><Play className="w-4 h-4" />Resume entries</button>
        ) : (
          <button onClick={() => act(() => api.pulseEntries(true), 'New entries stopped')} className="btn-danger text-[13px] inline-flex items-center gap-2"><OctagonX className="w-4 h-4" />Stop new entries</button>
        )}
      </div>

      <Health d={d} />
      {error && <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-2.5 text-[13px] text-red-400">Not updating: {error}</div>}
      {!d.broker_connected && (
        <div className="flex items-center gap-3 flex-wrap rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-[13px] text-gray-200">
          <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
          <span className="flex-1">Connect Zerodha before {hhmm(cfg.select_at)}. Without it nothing is selected, bought or sold, in paper mode too.</span>
          <button onClick={openZerodhaLogin} className="btn-primary !py-1.5 text-[12px]">Connect Zerodha</button>
        </div>
      )}
      {[...d.alerts, d.market.warning].filter(Boolean).map((a) => (
        <div key={a} role="alert" className="flex items-start gap-2 rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-2.5 text-[13px] text-red-400">
          <ShieldAlert className="w-4 h-4 mt-0.5 shrink-0" />{a}
        </div>
      ))}

      <div className="flex gap-1 border-b border-surface-3 overflow-x-auto overflow-y-hidden" role="tablist">
        {TABS.map(([id, label]) => (
          <button key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}
            className={`px-4 py-2.5 text-sm font-medium whitespace-nowrap border-b-2 -mb-px ${tab === id ? 'text-brand-400 border-brand-400' : 'text-gray-400 border-transparent hover:text-white'}`}>{label}</button>
        ))}
      </div>
      {tab === 'desk' && <Desk d={d} ask={ask} />}
      {tab === 'settings' && <SettingsForm d={d} save={async (u) => (await act(() => api.pulseConfig(u), 'Settings saved'))?.config} />}
      {tab === 'history' && <Section><Loaded load={loadHistory}>{(r) => (r.trades.length ? <Trades rows={r.trades} ask={ask} finished /> : <Empty>No finished trades yet.</Empty>)}</Loaded></Section>}
      {tab === 'log' && <Section><Loaded load={loadLog}>{(r) => <LogRows rows={r.log} />}</Loaded></Section>}

      {dialog?.type === 'mode' && dialog.mode === 'live' && (
        <Confirm title={`Trade ${dialog.index} with real money?`} word={dialog.index} action="Go live" danger onClose={close}
          onConfirm={(typed) => finish(() => api.pulseMode(dialog.index, 'live', typed), `${dialog.index} is live`)}>
          <p>From the next signal, {dialog.index} buys {cfg.indices[dialog.index].lots} lot(s) on Zerodha, with a stop GTT {cfg.stop_pct}% below the buy price.</p>
          <p>A stop does not cap the loss at {cfg.stop_pct}%: if the option opens lower the next morning, it is sold at the lower price.</p>
          <p>Paper positions that are open now stay paper.</p>
        </Confirm>
      )}
      {dialog?.type === 'mode' && dialog.mode === 'paper' && (
        <Confirm title={`Switch ${dialog.index} to paper?`} action="Switch to paper" onClose={close}
          onConfirm={() => finish(() => api.pulseMode(dialog.index, 'paper'), `${dialog.index} is on paper`)}>
          <p>New trades will be simulated. Live positions that are open now stay live and are still managed.</p>
        </Confirm>
      )}
      {dialog?.type === 'exit' && (
        <Confirm title={`Sell ${dialog.trade.index_key} ${fmtInt(dialog.trade.strike)} ${dialog.trade.side} now?`} action="Sell now" danger onClose={close}
          onConfirm={() => finish(() => api.pulseExit(dialog.trade.id), 'Selling')}>
          <p>{dialog.trade.mode === 'live' ? 'Cancels its GTT and sells' : 'Simulates selling'} {dialog.trade.qty} at the market price. This side is not bought again today.</p>
        </Confirm>
      )}
      {dialog?.type === 'exitAll' && (
        <Confirm title="Sell every Premium Pulse position?" word="SELL" action="Sell everything" danger onClose={close}
          onConfirm={() => finish(() => api.pulseExit(null), 'Selling everything')}>
          <p>Closes {d.positions.length} position(s), live and paper. Other engines are not touched. New entries stay {stopped ? 'stopped' : 'on; stop them separately'}.</p>
        </Confirm>
      )}
    </div>
  );
}
