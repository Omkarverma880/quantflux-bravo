import React, { useCallback, useEffect, useState } from 'react';
import { Ban, Check, Pencil, Users as UsersIcon, X } from 'lucide-react';
import { api } from '../api';
import { useToast } from '../ToastContext';

const BADGE = { pending: 'badge-yellow', approved: 'badge-green', blocked: 'badge-red' };
const ORDER = { pending: 0, approved: 1, blocked: 2 };
const when = (iso) => (iso ? new Date(iso).toLocaleString('en-IN', {
  timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }) : '—');
const shortName = (label) => label.split(':')[0];

/** Asks first when the person still has a live position: Bravo keeps managing it, but only while
 *  their Zerodha login lasts, and they can no longer renew it. */
const okToStop = (user, action) => {
  const live = user.open_positions.live;
  return window.confirm(live
    ? `${user.username} has ${live} live position${live > 1 ? 's' : ''} open. ${action}?\n\nBravo keeps managing it to its exit today. They cannot log in to Zerodha through Bravo again, so if it is still open tomorrow, only an exit order already placed at Zerodha protects it.`
    : `${action} for ${user.username}? It takes effect immediately.`);
};

function AccessDialog({ user, sections, onSave, onClose }) {
  const [picked, setPicked] = useState(user.status === 'approved' ? user.sections : ['score']);
  const toggle = (key) => setPicked((p) => {
    if (p.includes(key)) return p.filter((k) => k !== key && !(key === 'score' && k === 'trading'));
    return key === 'trading' ? [...new Set([...p, 'score', 'trading'])] : [...p, key];
  });
  useEffect(() => {
    const esc = (e) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', esc);
    return () => window.removeEventListener('keydown', esc);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-[60] bg-black/60 flex items-center justify-center p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={`Access for ${user.username}`} onClick={(e) => e.stopPropagation()}
           className="card w-full max-w-md space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-base font-semibold text-white">What can {user.username} see?</h2>
            <p className="text-xs text-gray-500 mt-0.5 truncate">{user.email}</p>
          </div>
          <button onClick={onClose} aria-label="Close" className="text-gray-500 hover:text-white"><X className="w-4 h-4" /></button>
        </div>
        <div className="space-y-2">
          {Object.entries(sections).map(([key, label]) => (
            <label key={key} className="flex items-start gap-3 rounded-lg border border-surface-3 bg-surface-2 p-3 cursor-pointer">
              <input type="checkbox" checked={picked.includes(key)} onChange={() => toggle(key)} className="mt-0.5 w-4 h-4 accent-blue-500" />
              <span className="text-sm text-gray-200">{label}</span>
            </label>
          ))}
        </div>
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="btn-ghost text-sm">Cancel</button>
          <button onClick={() => onSave(picked)} className="btn-primary text-sm">{user.status === 'approved' ? 'Save' : 'Approve'}</button>
        </div>
      </div>
    </div>
  );
}

export default function Users() {
  const toast = useToast();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [editing, setEditing] = useState(null);
  const closeDialog = useCallback(() => setEditing(null), []);

  const load = useCallback(() => api.getUsers().then((d) => { setData(d); setError(null); }).catch((e) => setError(e.message)), []);
  useEffect(() => {
    load();
    const t = setInterval(load, 60000);
    return () => clearInterval(t);
  }, [load]);

  const save = async (user, status, sections) => {
    if (status === 'blocked' && !okToStop(user, 'Block access')) return;
    if (status === 'approved' && user.sections.includes('trading') && !sections.includes('trading')
        && !okToStop(user, 'Turn off trading')) return;
    try {
      await api.setUserAccess(user.id, { status, sections });
      setEditing(null);
      toast.success(status === 'blocked' ? `${user.username} is blocked` : `Access saved for ${user.username}`);
      load();
    } catch (e) { toast.error(e.message); }
  };

  const users = [...(data?.users || [])].sort((a, b) => ORDER[a.status] - ORDER[b.status]);
  const waiting = users.filter((u) => u.status === 'pending').length;
  return (
    <div className="p-3 sm:p-6 space-y-5 max-w-[1400px] mx-auto">
      <div>
        <h1 className="text-xl sm:text-2xl font-bold text-white">Users</h1>
        <p className="text-sm text-gray-500 mt-0.5">Nobody sees anything until you approve them. Changes work immediately.</p>
      </div>
      {error && <div role="alert" className="rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-300">{error}</div>}
      <div className="bg-surface-1 border border-surface-3 rounded-xl p-4">
        <div className="flex items-center gap-2 mb-3">
          <UsersIcon className="w-4 h-4 text-brand-400" />
          <h2 className="text-sm font-semibold text-white">{data ? `${users.length} registered` : 'Loading…'}</h2>
          {waiting > 0 && <span className="badge-yellow">{waiting} waiting for approval</span>}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm min-w-[900px]">
            <thead className="text-[10px] text-gray-500 uppercase tracking-wider border-b border-surface-3">
              <tr>{['User', 'Joined', 'Last seen', 'Status', 'Can see', 'Open positions', ''].map((h) => <th key={h} className="text-left px-2 py-2 font-medium">{h}</th>)}</tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.id} className="border-b border-surface-3/60 hover:bg-surface-2/40">
                  <td className="px-2 py-2.5">
                    <p className="text-white font-medium">{u.username || `User ${u.id}`}{u.full_name && <span className="text-gray-500 font-normal"> · {u.full_name}</span>}</p>
                    <p className="text-xs text-gray-500">{u.email}{u.zerodha_user_name && ` · Zerodha: ${u.zerodha_user_name}`}</p>
                  </td>
                  <td className="px-2 py-2.5 text-xs text-gray-400 whitespace-nowrap">{when(u.joined)}</td>
                  <td className="px-2 py-2.5 text-xs text-gray-400 whitespace-nowrap">{when(u.last_seen)}</td>
                  <td className="px-2 py-2.5">{u.is_admin ? <span className="badge-blue">admin</span> : <span className={BADGE[u.status]}>{u.status}</span>}</td>
                  <td className="px-2 py-2.5 text-xs text-gray-300">
                    {u.is_admin ? 'Everything' : u.sections.map((s) => shortName(data.sections[s])).join(', ') || 'Nothing'}
                  </td>
                  <td className="px-2 py-2.5 text-xs text-gray-400 whitespace-nowrap">
                    {u.open_positions.live > 0 && <span className="text-red-400 font-semibold">{u.open_positions.live} live </span>}
                    {u.open_positions.paper > 0 && `${u.open_positions.paper} paper`}
                    {!u.open_positions.live && !u.open_positions.paper && '—'}
                  </td>
                  <td className="px-2 py-2.5">
                    {!u.is_admin && (
                      <div className="flex justify-end gap-2">
                        <button onClick={() => setEditing(u)} className="btn-primary !px-3 !py-1.5 text-xs flex items-center gap-1.5">
                          {u.status === 'approved' ? <><Pencil className="w-3 h-3" />Edit</> : <><Check className="w-3 h-3" />Approve</>}
                        </button>
                        {u.status !== 'blocked' && (
                          <button onClick={() => save(u, 'blocked', [])} className="btn-secondary !px-3 !py-1.5 text-xs flex items-center gap-1.5">
                            <Ban className="w-3 h-3" />Block
                          </button>
                        )}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      {editing && <AccessDialog user={editing} sections={data.sections} onClose={closeDialog} onSave={(s) => save(editing, 'approved', s)} />}
    </div>
  );
}
