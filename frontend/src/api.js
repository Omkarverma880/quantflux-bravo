async function request(path, options = {}) {
  const res = await fetch(`/api${path}`, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  if (res.status === 401) {
    window.location.replace('/');
    throw new Error('Session expired');
  }
  if (res.status === 403) window.dispatchEvent(new Event('access_refused'));
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join('; ') : body.detail;
    throw new Error(body.error || detail || `HTTP ${res.status}`);
  }
  return res.json();
}

const post = (path, body = {}) => request(path, { method: 'POST', body: JSON.stringify(body) });

const AUTO = '/index-strategy/oi-lab/autotrade';
const SCALPER = '/index-strategy/oi-lab/scalper';
const ORB = '/index-strategy/gap-score-orb';
const PULSE = '/index-strategy/premium-pulse';

export const api = {
  getMe: () => request('/user/me'),
  changePassword: (current, next) => post('/user/password', { current, new: next }),
  getUsers: () => request('/admin/users'),
  setUserAccess: (id, body) => request(`/admin/users/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  appLogout: () => request('/user/logout', { method: 'POST' }),

  getAuthStatus: () => request('/auth/status').then((s) => ({
    ...s,
    profile: s.profile && { name: s.profile.zerodha_user_name, user_id: s.profile.zerodha_user_id },
  })),
  logout: () => request('/auth/logout', { method: 'POST' }),

  getSummary: () => request('/account/summary'),
  getTradeHistory: () => request('/account/history'),

  getKiteCredentials: () => request('/admin/kite-credentials'),
  saveKiteCredentials: (body) => request('/admin/kite-credentials', { method: 'PUT', body: JSON.stringify(body) }),
  clearKiteCredentials: () => request('/admin/kite-credentials', { method: 'DELETE' }),

  getScore: (index) => request(`/score/latest?index=${index}`),
  getScoreDay: (index) => request(`/score/day?index=${index}&timeframe=1`),
  getEngines: () => request('/engines/status'),

  oiAutoDesk: () => request(`${AUTO}/desk`),
  oiAutoConfig: (updates) => post(`${AUTO}/config`, { updates }),
  oiAutoPositions: (day) => request(`${AUTO}/positions${day ? `?day=${day}` : ''}`),
  oiAutoSquareoff: (id) => post(`${AUTO}/positions/${id}/squareoff`),
  oiAutoUpdateExits: (id, body) => post(`${AUTO}/positions/${id}/exits`, body),

  scalperDesk: () => request(`${SCALPER}/desk`),
  scalperConfig: () => request(`${SCALPER}/config`),
  scalperSaveConfig: (updates) => post(`${SCALPER}/config`, { updates }),
  scalperResetConfig: () => post(`${SCALPER}/config/reset`),
  scalperLedger: (p) => request(`${SCALPER}/ledger?${new URLSearchParams(p)}`),
  scalperAnalytics: (p) => request(`${SCALPER}/analytics?${new URLSearchParams(p)}`),
  scalperRejected: (p) => request(`${SCALPER}/rejected?${new URLSearchParams(p)}`),
  scalperClear: (body) => post(`${SCALPER}/clear`, body),
  scalperLedgerDownload: async (kind, p) => {
    const res = await fetch(`/api${SCALPER}/ledger.${kind}?${new URLSearchParams(p)}`);
    if (!res.ok) throw new Error(`Download failed (${res.status})`);
    return res.blob();
  },

  pulseDesk: () => request(`${PULSE}/desk`),
  pulseHistory: () => request(`${PULSE}/history`),
  pulseLog: (tradeId) => request(`${PULSE}/log${tradeId ? `?trade_id=${tradeId}` : ''}`),
  pulseConfig: (updates) => post(`${PULSE}/config`, { updates }),
  pulseMode: (index, mode, confirm = '') => post(`${PULSE}/mode`, { index, mode, confirm }),
  pulseEntries: (stopped) => post(`${PULSE}/entries`, { stopped }),
  pulseExit: (id) => post(`${PULSE}/exit`, id ? { trade_id: id } : { all: true }),
  pulseAck: (id) => post(`${PULSE}/trades/${id}/ack`),

  gsoDesk: () => request(`${ORB}/desk`),
  gsoConfigSave: (updates) => post(`${ORB}/config`, { updates }),
  gsoSessions: (p) => request(`${ORB}/sessions?${new URLSearchParams(p)}`),
  gsoTrades: (p) => request(`${ORB}/trades?${new URLSearchParams(p)}`),
  gsoSquareoff: (id) => post(`${ORB}/trade/${id}/squareoff`),
  gsoResetSession: (index) => post(`${ORB}/session/${index}/reset`),
};

export function openZerodhaLogin() {
  const popup = window.open('/api/auth/login', 'zerodha_login', 'width=600,height=700');
  if (!popup) window.location.href = '/api/auth/login';
}
