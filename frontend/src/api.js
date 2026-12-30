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
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join('; ') : body.detail;
    throw new Error(body.error || detail || `HTTP ${res.status}`);
  }
  return res.json();
}

export const api = {
  getMe: () => request('/user/me'),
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
};

export function openZerodhaLogin() {
  const popup = window.open('/api/auth/login', 'zerodha_login', 'width=600,height=700');
  if (!popup) window.location.href = '/api/auth/login';
}
