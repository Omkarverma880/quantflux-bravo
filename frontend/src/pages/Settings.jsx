import React, { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle, Copy, Eye, EyeOff, Key, Lock, LogIn, Save, Trash2 } from 'lucide-react';
import { api, openZerodhaLogin } from '../api';
import { useAuth } from '../AuthContext';
import { useToast } from '../ToastContext';

function SecretInput({ id, label, hint, value, onChange, placeholder, autoComplete = 'new-password' }) {
  const [show, setShow] = useState(false);
  const Icon = show ? EyeOff : Eye;
  return (
    <div>
      <label htmlFor={id} className="block text-sm text-gray-300 mb-1.5">
        {label} {hint && <span className="text-xs text-gray-500">{hint}</span>}
      </label>
      <div className="relative">
        <input id={id} type={show ? 'text' : 'password'} value={value} placeholder={placeholder} autoComplete={autoComplete}
               onChange={(e) => onChange(e.target.value)} className="input-field w-full pr-11" />
        <button type="button" onClick={() => setShow(!show)} aria-label={show ? `Hide ${label}` : `Show ${label}`}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-gray-500 hover:text-white">
          <Icon className="w-4 h-4" />
        </button>
      </div>
    </div>
  );
}

function PasswordCard() {
  const toast = useToast();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [saving, setSaving] = useState(false);
  const save = async (e) => {
    e.preventDefault();
    setSaving(true);
    try {
      await api.changePassword(current, next);
      toast.success('Password changed');
      setCurrent(''); setNext('');
    } catch (err) { toast.error(err.message); } finally { setSaving(false); }
  };
  return (
    <form onSubmit={save} className="card space-y-5">
      <h2 className="flex items-center gap-2 text-base font-semibold text-white border-b border-surface-3 pb-3"><Lock className="w-4 h-4 text-brand-400" />Change password</h2>
      <SecretInput id="currentPw" label="Current password" value={current} onChange={setCurrent} autoComplete="current-password" />
      <SecretInput id="newPw" label="New password" hint="at least 8 characters" value={next} onChange={setNext} />
      <button type="submit" disabled={saving || !current || next.length < 8} className="btn-primary text-sm disabled:opacity-50">
        {saving ? 'Saving…' : 'Change password'}
      </button>
    </form>
  );
}

export default function Settings() {
  const trades = useAuth().user.sections.includes('trading');
  return (
    <div className="p-3 sm:p-6 space-y-6 max-w-4xl mx-auto">
      {trades ? <ZerodhaSettings /> : <h1 className="text-xl sm:text-2xl font-bold text-white">Settings</h1>}
      <PasswordCard />
    </div>
  );
}

function ZerodhaSettings() {
  const toast = useToast();
  const [conn, setConn] = useState(null);
  const [creds, setCreds] = useState(null);
  const [apiKey, setApiKey] = useState('');
  const [apiSecret, setApiSecret] = useState('');
  const [saving, setSaving] = useState(false);
  const redirectUrl = `${window.location.origin}/api/auth/callback`;

  const load = useCallback(() => {
    api.getAuthStatus().then(setConn).catch((e) => toast.error(e.message));
    api.getKiteCredentials().then(setCreds).catch((e) => toast.error(e.message));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    load();
    window.addEventListener('zerodha_connected', load);
    window.addEventListener('zerodha_disconnected', load);
    return () => {
      window.removeEventListener('zerodha_connected', load);
      window.removeEventListener('zerodha_disconnected', load);
    };
  }, [load]);

  const dirty = apiKey.trim() || apiSecret.trim();
  const save = async (e) => {
    e.preventDefault();
    setSaving(true);
    try {
      await api.saveKiteCredentials({ api_key: apiKey.trim(), api_secret: apiSecret.trim() });
      toast.success('Saved. Reconnect Zerodha to use the new credentials.');
      setApiKey(''); setApiSecret('');
      load();
    } catch (err) { toast.error(err.message); } finally { setSaving(false); }
  };
  const clear = async () => {
    if (!window.confirm('Remove your stored Kite API key and secret?')) return;
    try { await api.clearKiteCredentials(); toast.success('Credentials removed'); load(); } catch (err) { toast.error(err.message); }
  };
  const copy = () => navigator.clipboard.writeText(redirectUrl)
    .then(() => toast.success('Redirect URL copied'))
    .catch(() => toast.error('Could not copy. Select the URL and copy it manually.'));

  return (
    <form onSubmit={save} className="space-y-6">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h1 className="text-xl sm:text-2xl font-bold text-white">Settings</h1>
          <p className="text-sm text-gray-500 mt-0.5">Saved to your account and applied instantly</p>
        </div>
        <button type="submit" disabled={!dirty || saving} className="btn-primary flex items-center gap-2 text-sm disabled:opacity-50">
          <Save className="w-4 h-4" />{saving ? 'Saving…' : 'Save Changes'}
        </button>
      </div>

      <div className="card">
        <h2 className="flex items-center gap-2 text-base font-semibold text-white mb-4"><Key className="w-4 h-4 text-brand-400" />Zerodha Connection</h2>
        {conn?.authenticated ? (
          <div className="rounded-lg border border-green-500/20 bg-green-500/5 p-4">
            <p className="flex items-center gap-2 text-green-400 font-medium mb-3"><CheckCircle className="w-4 h-4" />Connected</p>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
              <p className="text-gray-500">Name: <span className="text-white ml-1">{conn.profile?.name || '—'}</span></p>
              <p className="text-gray-500">User ID: <span className="text-white mono ml-1">{conn.profile?.user_id || '—'}</span></p>
            </div>
          </div>
        ) : (
          <div className="rounded-lg border border-surface-3 bg-surface-2 p-4 flex items-center justify-between gap-3 flex-wrap">
            <p className="text-sm text-gray-400">{conn ? 'Not connected today' : 'Checking…'}</p>
            <button type="button" onClick={openZerodhaLogin} disabled={!creds?.has_api_key || !creds?.has_secret}
                    className="btn-primary flex items-center gap-2 text-sm disabled:opacity-50">
              <LogIn className="w-4 h-4" />Connect Zerodha
            </button>
          </div>
        )}
      </div>

      <div className="card space-y-5">
        <h2 className="flex items-center gap-2 text-base font-semibold text-white border-b border-surface-3 pb-3"><Key className="w-4 h-4 text-brand-400" />Kite API Credentials</h2>
        <SecretInput id="apiKey" label="API Key" hint={creds?.has_api_key ? 'leave blank to keep the current one' : ''}
                     value={apiKey} onChange={setApiKey} placeholder={creds?.has_api_key ? `Saved: ${creds.api_key_masked}` : 'Enter your Kite API key'} />
        <SecretInput id="apiSecret" label="API Secret" hint={creds?.has_secret ? 'leave blank to keep the current one' : ''}
                     value={apiSecret} onChange={setApiSecret} placeholder={creds?.has_secret ? 'Saved (encrypted)' : 'Enter your Kite API secret'} />
        <div>
          <label htmlFor="redirect" className="block text-sm text-gray-300 mb-1.5">Redirect URL</label>
          <div className="flex gap-2">
            <input id="redirect" readOnly value={redirectUrl} className="input-field flex-1 min-w-0 text-gray-400" />
            <button type="button" onClick={copy} className="btn-secondary flex items-center gap-2 text-sm"><Copy className="w-4 h-4" />Copy</button>
          </div>
          <p className="mt-2 flex items-start gap-2 text-xs text-yellow-400 bg-yellow-500/5 border border-yellow-500/20 rounded-lg p-3">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-px" />
            <span>Paste this as the <b>Redirect URL</b> in your <a className="underline" target="_blank" rel="noreferrer" href="https://developers.kite.trade/apps">Zerodha Kite Developer Console</a>.</span>
          </p>
        </div>
        {creds?.source === 'db' && (
          <button type="button" onClick={clear} className="text-xs text-gray-500 hover:text-red-300 flex items-center gap-1.5"><Trash2 className="w-3.5 h-3.5" />Remove saved credentials</button>
        )}
      </div>
    </form>
  );
}
