/*
 * Shared sidebar for Dashboard, Settings and OI X-Ray.
 *
 * Each page loads this script and calls `QBSidebar.mount(activeKey)`
 * on boot. The sidebar paints its own markup into <aside id="sideMount">,
 * then live-polls /api/auth/status and /api/user/me for the Zerodha dock
 * pill and the operator's name/email.
 *
 * Why a shared JS module instead of HTML duplication: nav items change
 * as phases ship (OI X-Ray today, Scalper / ORB soon, Margin / Kill
 * Switch later). One file keeps the three pages aligned.
 */
(function (global) {
  'use strict';

  const SVG = {
    dashboard:
      '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="9" rx="2"/><rect x="14" y="3" width="7" height="5" rx="2"/><rect x="14" y="12" width="7" height="9" rx="2"/><rect x="3" y="16" width="7" height="5" rx="2"/></svg>',
    market:
      '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3v18h18"/><polyline points="7 14 11 10 15 13 21 6"/></svg>',
    flask:
      '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M10 2v6l-4 8a4 4 0 0 0 3.6 5.8h4.8A4 4 0 0 0 18 16l-4-8V2"/><line x1="9" y1="2" x2="15" y2="2"/></svg>',
    equity:
      '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="7" width="18" height="12" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>',
    index:
      '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>',
    cog:
      '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
    refresh:
      '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>',
    out:
      '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="M16 17l5-5-5-5"/><path d="M21 12H9"/></svg>',
    chev:
      '<svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 6 15 12 9 18"/></svg>',
  };

  // Each entry: { key, label, href, icon, soon?, sub?: [...] }
  const NAV = [
    { key: 'dashboard', label: 'Dashboard', href: '/dashboard', icon: SVG.dashboard },
    { key: 'market-dashboard', label: 'Market Dashboard', href: '#', icon: SVG.market, soon: true },
    { section: 'Research & Strategies', items: [
      { key: 'research', label: 'Research', href: '#', icon: SVG.flask, soon: true, chev: true },
      { key: 'equity-strategies', label: 'Equity Strategies', href: '#', icon: SVG.equity, soon: true, chev: true },
      { key: 'index-strategies', label: 'Index Strategies', href: '#', icon: SVG.index, expandable: true, sub: [
        { key: 'oi-xray', label: 'OI X-Ray', href: '/oi-xray' },
      ] },
    ]},
    { section: 'Account', items: [
      { key: 'settings', label: 'Settings', href: '/settings', icon: SVG.cog, chev: true },
    ]},
  ];

  function el(html) { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstChild; }

  function renderItem(item, active) {
    const isActive = item.key === active;
    const soonChip = item.soon ? '<span class="chev" style="font-size:9.5px;letter-spacing:.14em">SOON</span>' : '';
    const chev = (item.chev || item.expandable) && !item.soon ? (item.expandable ? SVG.chev.replace('class="chev"', 'class="chev caret"') : '<span class="chev">›</span>') : '';
    const cls = 'nav-item' + (isActive ? ' active' : '') + (item.soon ? ' disabled' : '') + (item.expandable ? ' expandable' : '');
    const attrs = isActive ? ' aria-current="page"' : '';
    return `<a class="${cls}" href="${item.href}" data-key="${item.key}"${attrs}>${item.icon || ''}${item.label}${soonChip}${chev}</a>`;
  }

  function renderSub(sub, active) {
    const items = sub.map(s => {
      const isActive = s.key === active;
      return `<a class="nav-sub${isActive ? ' active' : ''}" href="${s.href}" data-key="${s.key}"${isActive ? ' aria-current="page"' : ''}>${s.label}</a>`;
    }).join('');
    return `<div class="nav-sub-wrap">${items}</div>`;
  }

  function renderNav(active) {
    const html = [];
    NAV.forEach(block => {
      if (block.section) {
        html.push(`<div class="sec-label">${block.section}</div>`);
        block.items.forEach(item => {
          html.push(renderItem(item, active));
          if (item.sub) html.push(renderSub(item.sub, active));
        });
      } else {
        html.push(renderItem(block, active));
      }
    });
    return html.join('');
  }

  function render(active) {
    return `
      <div class="brand-row">
        <span class="brand-dot" aria-hidden="true"></span>
        <a class="brand-text" href="/dashboard">quantflux-bravo</a>
      </div>
      <nav class="side" aria-label="Primary">${renderNav(active)}</nav>
      <div class="dock">
        <div class="zerodha-pill off" id="dockZer" title="Zerodha session">
          <span class="d"></span>
          <span class="lbl">ZERODHA</span>
          <span class="nm" id="dockZerNm">offline</span>
          <div class="zact">
            <a class="mini" id="zRefresh" href="/api/auth/login" title="Refresh / connect Zerodha" aria-label="Refresh Zerodha">${SVG.refresh}</a>
            <button class="mini danger" id="zLogout" type="button" title="Sign out of Zerodha" aria-label="Sign out of Zerodha">${SVG.out}</button>
          </div>
        </div>
        <div class="user-card">
          <span class="ava" id="dockAva">?</span>
          <div class="user-meta">
            <div class="nm" id="dockNm">—</div>
            <div class="em" id="dockEm">—</div>
          </div>
          <button class="icon-btn" id="dockLogout" title="Sign out" aria-label="Sign out of the app">${SVG.out}</button>
        </div>
      </div>
    `;
  }

  async function api(method, path, body) {
    const init = { method, credentials: 'same-origin', headers: { 'Content-Type': 'application/json' } };
    if (body !== undefined) init.body = JSON.stringify(body);
    const r = await fetch(path, init);
    let data = null; try { data = await r.json(); } catch (e) {}
    return { ok: r.ok, status: r.status, data };
  }

  function initial(s) { return (s || '?').trim().charAt(0).toUpperCase(); }

  async function pollDock() {
    const [me, auth] = await Promise.all([api('GET', '/api/user/me'), api('GET', '/api/auth/status')]);
    if (me.ok && me.data.signed_in && me.data.user) {
      const u = me.data.user;
      const label = u.full_name || u.username;
      document.getElementById('dockAva').textContent = initial(label);
      document.getElementById('dockNm').textContent = label;
      document.getElementById('dockEm').textContent = u.email || '';
    }
    if (auth.ok) {
      const conn = !!auth.data.authenticated;
      const dz = document.getElementById('dockZer');
      if (dz) {
        dz.classList.toggle('on', conn); dz.classList.toggle('off', !conn);
        const p = auth.data.profile || {};
        const label = conn ? (p.zerodha_user_name || p.zerodha_user_id || 'connected') : 'offline';
        const sub = conn && p.zerodha_user_id && p.zerodha_user_name ? ' · ' + p.zerodha_user_id : '';
        document.getElementById('dockZerNm').textContent = label + sub;
      }
    }
    return { user: me.data && me.data.user, auth: auth.data || {} };
  }

  function wireDockActions() {
    const z = document.getElementById('zLogout');
    if (z) z.addEventListener('click', async () => {
      if (!confirm('Sign out of Zerodha (your app session stays active)?')) return;
      const r = await api('POST', '/api/auth/logout');
      if (r.ok) { pollDock(); if (global.QBToast) global.QBToast('Zerodha session cleared'); }
    });
    const l = document.getElementById('dockLogout');
    if (l) l.addEventListener('click', async (e) => {
      e.preventDefault(); e.stopPropagation();
      if (!confirm('Sign out of the app?')) return;
      await api('POST', '/api/user/logout');
      location.href = '/';
    });
  }

  function mount(active, mountEl) {
    const host = mountEl || document.getElementById('sideMount');
    if (!host) return Promise.resolve(null);
    host.innerHTML = render(active);
    wireDockActions();
    const first = pollDock();
    setInterval(pollDock, 15_000);
    return first;
  }

  global.QBSidebar = { mount };
})(window);
