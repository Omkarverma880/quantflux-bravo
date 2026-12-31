import React, { useState, useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { NavLink, Outlet, useLocation } from 'react-router-dom';
import { api, openZerodhaLogin } from '../api';
import { useAuth } from '../AuthContext';
import { ErrorBoundary } from './ErrorBoundary';
import { LogoIcon, LogoFull } from './QuantFluxLogo';
import ThemePicker from './ThemeRibbon';
import {
  LayoutDashboard, Settings, LogIn, LogOut, RefreshCw, Activity, Radio, ChevronLeft,
  Menu, History, X, Power, ChevronDown,
} from 'lucide-react';

const NAV = [
  { to: '/dashboard', icon: LayoutDashboard, label: 'Dashboard' },
  {
    label: 'Index Strategies', icon: Activity,
    children: [
      { to: '/index-strategy/oi-lab', label: 'OI Lab (option X-ray)' },
      { to: '/index-strategy/premium-pulse', label: 'Premium Pulse BTST' },
    ],
  },
  { to: '/history', icon: History, label: 'Trade History' },
  { to: '/settings', icon: Settings, label: 'Settings' },
];

/* ─────────────────────────────────────────────────────────────────────── */
/*  Pro-polish helpers for the sidebar — tooltip + nav styling primitives    */
/* ─────────────────────────────────────────────────────────────────────── */

/** CollapsedTip — floating pill rendered in a portal, anchored to the right
 *  of the wrapped element. Shows only when `enabled` (i.e. sidebar collapsed).
 *  Uses fixed positioning + document.body portal so the sidebar's overflow
 *  cannot clip it. Has a small arrow pointer back to the icon. */
function CollapsedTip({ label, enabled, children }) {
  const [pos, setPos] = useState(null);
  const ref = useRef(null);
  const show = () => {
    if (!enabled) return;
    const r = ref.current?.getBoundingClientRect();
    if (!r) return;
    setPos({ left: r.right + 10, top: r.top + r.height / 2 });
  };
  const hide = () => setPos(null);
  // Re-hide if the user scrolls or resizes mid-hover
  useEffect(() => {
    if (!pos) return undefined;
    window.addEventListener('scroll', hide, true);
    window.addEventListener('resize', hide);
    return () => { window.removeEventListener('scroll', hide, true); window.removeEventListener('resize', hide); };
  }, [pos]);
  return (
    <>
      <div ref={ref} onMouseEnter={show} onMouseLeave={hide} onFocus={show} onBlur={hide}>
        {children}
      </div>
      {pos && enabled && createPortal(
        <div className="fixed z-[100] pointer-events-none" style={{ left: pos.left, top: pos.top }}>
          <div className="relative -translate-y-1/2 rounded-md border border-surface-3
                          bg-surface-1 px-3 py-1.5 text-[12px] font-semibold text-white
                          shadow-[0_10px_30px_rgba(0,0,0,0.5)] whitespace-nowrap">
            {label}
            <span className="absolute -left-[5px] top-1/2 -translate-y-1/2 w-2 h-2 rotate-45
                             bg-surface-1 border-l border-b border-surface-3" />
          </div>
        </div>,
        document.body,
      )}
    </>
  );
}

/** SectionLabel — tiny uppercase group header shown in the expanded sidebar
 *  to separate NAV zones. Produces zero UI when collapsed. */
function SectionLabel({ children, collapsed }) {
  if (collapsed) {
    return <div className="mx-3 my-2 h-px bg-surface-3/60" aria-hidden="true" />;
  }
  return (
    <div className="px-3 pt-4 pb-1.5 text-[9.5px] font-bold uppercase tracking-[0.2em] text-gray-500 select-none">
      {children}
    </div>
  );
}

/** Icon chip — small rounded container around nav icons for a tactile pro feel.
 *  Fills with brand tint when active, surface-3 when hovered, subtle when idle. */
function IconChip({ children, active }) {
  return (
    <span className={`inline-flex items-center justify-center w-7 h-7 rounded-md shrink-0 transition-all duration-150 ${
      active
        ? 'bg-brand-500/20 text-brand-300 ring-1 ring-brand-400/30 shadow-[0_0_14px_rgba(59,130,246,0.25)]'
        : 'bg-transparent text-gray-400 group-hover:bg-surface-3 group-hover:text-white'
    }`}>
      {children}
    </span>
  );
}

export default function Layout() {
  const [auth, setAuth] = useState({ authenticated: false, profile: null });
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [openGroups, setOpenGroups] = useState({});
  const location = useLocation();
  const { logout: appLogout, user } = useAuth();

  // Close mobile sidebar on route change
  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    api.getAuthStatus().then(setAuth).catch(() => {});
  }, [location.pathname]);

  // The Zerodha popup announces success on this channel.
  useEffect(() => {
    const channel = new BroadcastChannel('bravo');
    channel.onmessage = () => {
      api.getAuthStatus().then(setAuth).catch(() => {});
      window.dispatchEvent(new Event('zerodha_connected'));
    };
    return () => channel.close();
  }, []);

  const handleLogin = openZerodhaLogin;

  const handleLogout = async () => {
    await api.logout();
    setAuth({ authenticated: false, profile: null });
    window.dispatchEvent(new Event('zerodha_disconnected'));
  };

  return (
    <div className="flex h-screen overflow-hidden">
      {/* Mobile overlay */}
      {mobileOpen && (
        <div
          className="fixed inset-0 bg-black/60 z-40 lg:hidden"
          onClick={() => setMobileOpen(false)}
        />
      )}

      {/* Mobile top bar */}
      <div className="fixed top-0 left-0 right-0 h-14 bg-surface-1 border-b border-surface-3 flex items-center px-4 z-30 lg:hidden">
        <button onClick={() => setMobileOpen(true)} className="text-gray-400 hover:text-white">
          <Menu className="w-5 h-5" />
        </button>
        <div className="flex items-center gap-2.5 ml-3">
          <LogoIcon size={28} />
          <span className="text-sm font-bold bg-gradient-to-r from-brand-400 to-brand-600 bg-clip-text text-transparent">
            QuantFlux Bravo
          </span>
        </div>
      </div>

      {/* Sidebar */}
      <aside
        className={`
          fixed lg:relative z-50
          ${mobileOpen ? 'translate-x-0' : '-translate-x-full'} lg:translate-x-0
          ${collapsed ? 'w-[68px]' : 'w-60'}
          flex flex-col bg-surface-1 border-r border-surface-3 transition-all duration-300 shrink-0
          h-full
        `}
      >
        {/* Logo — when collapsed, still shows an identifiable QF brand mark */}
        <div className="flex items-center h-16 border-b border-surface-3 px-3 overflow-hidden">
          {collapsed ? (
            <div className="mx-auto flex flex-col items-center leading-none"
                 title="QuantFlux Bravo">
              <LogoIcon size={30} className="drop-shadow-[0_0_8px_rgba(59,130,246,0.55)]" />
              <div className="text-[9px] font-black tracking-[0.2em] mt-0.5
                              bg-gradient-to-r from-brand-400 to-brand-600 bg-clip-text text-transparent">
                QF
              </div>
            </div>
          ) : (
            <>
              <LogoFull height={30} className="shrink-0" />
              {/* Mobile close button */}
              <button
                onClick={() => setMobileOpen(false)}
                className="ml-auto text-gray-400 hover:text-white lg:hidden"
              >
                <X className="w-5 h-5" />
              </button>
            </>
          )}
        </div>

        {/* Nav Links — pro polish: left accent bar on active, icon chips,
            custom floating tooltips when collapsed, soft section dividers. */}
        <nav className="flex-1 py-3 px-2 space-y-0.5 overflow-y-auto qf-sidebar-scroll">
          {NAV.map((item, idx) => {
            const Icon = item.icon;
            // insert a subtle section label before the first group (Research)
            // and before the "Portfolio" tail — purely visual, zero data change.
            const sectionBefore =
              item.label === 'Index Strategies' ? 'Research & Strategies' :
              item.label === 'Trade History' ? 'Account' : null;

            // Nested group (e.g. Research)
            if (item.children) {
              const groupActive = item.children.some((c) => location.pathname.startsWith(c.to));
              const open = openGroups[item.label] ?? true;
              return (
                <React.Fragment key={item.label}>
                  {sectionBefore && <SectionLabel collapsed={collapsed}>{sectionBefore}</SectionLabel>}
                  <CollapsedTip label={item.label} enabled={collapsed}>
                    <button
                      onClick={() => setOpenGroups((g) => ({ ...g, [item.label]: !open }))}
                      aria-label={item.label}
                      className={`group relative w-full flex items-center ${collapsed ? 'justify-center' : 'gap-2.5'}
                                  px-2.5 py-2 rounded-lg transition-all duration-150
                                  ${groupActive
                                    ? 'text-white bg-brand-500/10'
                                    : 'text-gray-400 hover:text-white hover:bg-surface-2'}`}
                    >
                      {groupActive && (
                        <span aria-hidden="true"
                          className="absolute left-0 top-1.5 bottom-1.5 w-[3px] rounded-r-full
                                     bg-gradient-to-b from-brand-400 to-brand-600 shadow-[0_0_8px_rgba(59,130,246,0.6)]" />
                      )}
                      <IconChip active={groupActive}>
                        <Icon className="w-4 h-4" />
                      </IconChip>
                      {!collapsed && (
                        <>
                          <span className="font-semibold text-[13px] flex-1 text-left">{item.label}</span>
                          <ChevronDown className={`w-3.5 h-3.5 text-gray-500 transition-transform ${open ? '' : '-rotate-90'}`} />
                        </>
                      )}
                    </button>
                  </CollapsedTip>
                  {!collapsed && open && (
                    <div className="mt-0.5 mb-1 ml-5 pl-3 border-l border-surface-3/70 space-y-0.5">
                      {item.children.map((c) => (
                        <NavLink
                          key={c.to}
                          to={c.to}
                          className={({ isActive }) =>
                            `relative block pl-3 pr-2 py-1.5 rounded-md text-[12.5px] transition-all duration-150 ${
                              isActive
                                ? 'text-brand-300 bg-brand-500/10 font-semibold'
                                : 'text-gray-400 hover:text-white hover:bg-surface-2'
                            }`
                          }
                        >
                          {({ isActive }) => (
                            <>
                              {isActive && (
                                <span aria-hidden="true"
                                  className="absolute -left-[13px] top-1/2 -translate-y-1/2 w-1.5 h-1.5 rounded-full
                                             bg-brand-400 shadow-[0_0_8px_rgba(59,130,246,0.7)]" />
                              )}
                              {c.label}
                            </>
                          )}
                        </NavLink>
                      ))}
                    </div>
                  )}
                </React.Fragment>
              );
            }
            // Standard link
            return (
              <React.Fragment key={item.to}>
                {sectionBefore && <SectionLabel collapsed={collapsed}>{sectionBefore}</SectionLabel>}
                <CollapsedTip label={item.label} enabled={collapsed}>
                  <NavLink
                    to={item.to}
                    aria-label={item.label}
                    className={({ isActive }) =>
                      `group relative flex items-center ${collapsed ? 'justify-center' : 'gap-2.5'}
                        px-2.5 py-2 rounded-lg transition-all duration-150
                        ${isActive
                          ? 'text-white bg-brand-500/10'
                          : 'text-gray-400 hover:text-white hover:bg-surface-2'}`
                    }
                  >
                    {({ isActive }) => (
                      <>
                        {isActive && (
                          <span aria-hidden="true"
                            className="absolute left-0 top-1.5 bottom-1.5 w-[3px] rounded-r-full
                                       bg-gradient-to-b from-brand-400 to-brand-600
                                       shadow-[0_0_8px_rgba(59,130,246,0.6)]" />
                        )}
                        <IconChip active={isActive}>
                          <Icon className="w-4 h-4" />
                        </IconChip>
                        {!collapsed && (
                          <span className={`font-semibold text-[13px] ${isActive ? 'text-white' : ''}`}>
                            {item.label}
                          </span>
                        )}
                      </>
                    )}
                  </NavLink>
                </CollapsedTip>
              </React.Fragment>
            );
          })}
        </nav>

        {/* ── Account dock (unified bottom panel) ──────────────────── */}
        <div className="p-3 border-t border-surface-3 space-y-2">
          {collapsed ? (
            /* Collapsed: a tidy column of icon buttons */
            <>
              {user && (
                <CollapsedTip label={`${user.full_name || user.username}${user.email ? ` · ${user.email}` : ''}`} enabled>
                  <div className="flex justify-center">
                    <div className="w-8 h-8 rounded-full bg-gradient-to-br from-brand-500 to-brand-700 flex items-center justify-center
                                    ring-2 ring-brand-500/20 shadow-[0_4px_12px_-2px_rgba(59,130,246,0.5)]">
                      <span className="text-[13px] font-black text-white leading-none">
                        {(user.full_name || user.username || '?').trim().charAt(0).toUpperCase()}
                      </span>
                    </div>
                  </div>
                </CollapsedTip>
              )}
              {auth.authenticated ? (
                <CollapsedTip label={`Zerodha · ${auth.profile?.name || 'Connected'} · ${auth.profile?.user_id || ''} · click to re-login (session expired?)`} enabled>
                  <button onClick={handleLogin} aria-label="Re-login to Zerodha"
                    className="w-full flex items-center justify-center py-1 rounded-lg hover:bg-surface-2 transition-colors">
                    <div className="w-8 h-8 rounded-full bg-green-500/15 flex items-center justify-center
                                    ring-1 ring-green-500/30 shadow-[0_0_10px_rgba(16,185,129,0.25)]">
                      <Radio className="w-3.5 h-3.5 text-green-400" />
                    </div>
                  </button>
                </CollapsedTip>
              ) : (
                <CollapsedTip label="Login to Zerodha" enabled>
                  <button onClick={handleLogin} aria-label="Login to Zerodha"
                    className="w-full flex items-center justify-center py-2 rounded-lg bg-brand-600 hover:bg-brand-700 text-white
                               shadow-[0_6px_16px_-4px_rgba(37,99,235,0.6)]">
                    <LogIn className="w-4 h-4" />
                  </button>
                </CollapsedTip>
              )}
              <ThemePicker collapsed={collapsed} />
              <CollapsedTip label="Sign out" enabled>
                <button onClick={appLogout} aria-label="Sign out"
                  className="w-full flex items-center justify-center py-2 rounded-lg text-gray-500 hover:text-red-300 hover:bg-red-500/10 transition-colors">
                  <Power className="w-4 h-4" />
                </button>
              </CollapsedTip>
              <CollapsedTip label="Expand sidebar" enabled>
                <button onClick={() => setCollapsed(false)} aria-label="Expand sidebar"
                  className="w-full flex items-center justify-center py-1.5 rounded-md text-gray-500 hover:text-white hover:bg-surface-2 transition-colors">
                  <Menu className="w-4 h-4" />
                </button>
              </CollapsedTip>
            </>
          ) : (
            /* Expanded: one continuous account card + a slim collapse bar */
            <>
              {/* No overflow-hidden here: it would clip the theme picker popover. */}
              <div className="rounded-xl border border-surface-3 bg-gradient-to-br from-surface-2/70 to-surface-1
                              shadow-[0_2px_8px_rgba(0,0,0,0.25)]">
                {/* Zerodha broker strip — status chip when connected, CTA when not */}
                {auth.authenticated ? (
                  <div className="flex items-center gap-2 px-3 py-1.5 rounded-t-xl bg-surface-2/60 border-b border-surface-3">
                    <span className="relative flex items-center justify-center">
                      <span className="w-1.5 h-1.5 rounded-full bg-green-400" />
                      <span className="absolute w-1.5 h-1.5 rounded-full bg-green-400 animate-ping opacity-60" />
                    </span>
                    <span className="text-[9.5px] uppercase tracking-[0.14em] text-gray-500 font-bold">Zerodha</span>
                    <span className="text-[11px] text-gray-200 truncate flex-1 min-w-0">
                      {auth.profile?.name || 'Connected'}
                    </span>
                    <span className="text-[10px] font-mono text-gray-500 shrink-0">{auth.profile?.user_id}</span>
                    {/* Re-login: forces a fresh OAuth flow — the fix when the Zerodha session expired. */}
                    <button
                      onClick={handleLogin}
                      aria-label="Re-login to Zerodha"
                      title="Re-login to Zerodha (session expired?)"
                      className="shrink-0 w-6 h-6 flex items-center justify-center rounded text-gray-500
                                 hover:text-brand-200 hover:bg-brand-500/10 transition-colors"
                    >
                      <RefreshCw className="w-3.5 h-3.5" />
                    </button>
                    {/* Disconnect Zerodha (without signing out of the app). */}
                    <button
                      onClick={handleLogout}
                      aria-label="Disconnect Zerodha"
                      title="Disconnect Zerodha"
                      className="shrink-0 w-6 h-6 flex items-center justify-center rounded text-gray-500
                                 hover:text-red-300 hover:bg-red-500/10 transition-colors"
                    >
                      <LogOut className="w-3.5 h-3.5" />
                    </button>
                  </div>
                ) : (
                  <button
                    onClick={handleLogin}
                    aria-label="Login to Zerodha"
                    className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-t-xl bg-brand-600 hover:bg-brand-700 text-white text-xs font-medium
                               transition-colors border-b border-surface-3"
                  >
                    <LogIn className="w-3.5 h-3.5" />
                    Connect Zerodha
                  </button>
                )}

                {/* App-user identity — primary row */}
                {user && (
                  <div className="flex items-center gap-2.5 px-3 py-2.5">
                    <div className="w-9 h-9 rounded-full bg-gradient-to-br from-brand-500 to-brand-700 flex items-center justify-center shrink-0
                                    ring-2 ring-brand-500/20 shadow-[0_4px_12px_-2px_rgba(59,130,246,0.5)]">
                      <span className="text-sm font-black text-white leading-none">
                        {(user.full_name || user.username || '?').trim().charAt(0).toUpperCase()}
                      </span>
                    </div>
                    <div className="flex-1 min-w-0">
                      <p className="text-[12.5px] font-bold text-white truncate leading-tight">
                        {user.full_name || user.username}
                      </p>
                      <p className="text-[10px] text-gray-500 truncate leading-tight mt-0.5">
                        {user.email || user.username}
                      </p>
                    </div>
                    <button
                      onClick={appLogout}
                      aria-label="Sign out"
                      title="Sign out"
                      className="shrink-0 w-7 h-7 flex items-center justify-center rounded-md text-gray-500
                                 hover:text-red-300 hover:bg-red-500/10 transition-colors"
                    >
                      <Power className="w-4 h-4" />
                    </button>
                  </div>
                )}

                {/* Theme picker — flush inside the same card so it reads as one unit */}
                <div className="border-t border-surface-3 px-1 py-1">
                  <ThemePicker collapsed={collapsed} />
                </div>
              </div>

              {/* Slim collapse bar */}
              <button
                onClick={() => setCollapsed(true)}
                aria-label="Collapse sidebar"
                className="w-full flex items-center justify-center gap-1.5 py-1 rounded-md text-[10px] uppercase tracking-wider
                           text-gray-600 hover:text-gray-300 hover:bg-surface-2 transition-colors"
              >
                <ChevronLeft className="w-3 h-3" />
                <span>Collapse</span>
              </button>
            </>
          )}
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 overflow-auto pt-14 lg:pt-0">
        <ErrorBoundary>
          <Outlet />
        </ErrorBoundary>
      </main>
    </div>
  );
}
