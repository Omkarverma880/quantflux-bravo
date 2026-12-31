import React from 'react';
import { Activity, History, LayoutDashboard, Settings as SettingsIcon, Users as UsersIcon } from 'lucide-react';
import Dashboard from './pages/Dashboard';
import OILab from './pages/OILab';
import PremiumPulse from './pages/PremiumPulse';
import Settings from './pages/Settings';
import TradeHistory from './pages/TradeHistory';
import Users from './pages/Users';

/* Every signed-in page. The sidebar and the routes both come from this list. `needs` is a section
   from app/access.py; the server checks the same section, so hiding a page here is only tidiness. */
const NAV = [
  { to: '/dashboard', icon: LayoutDashboard, label: 'Dashboard', element: <Dashboard />, needs: 'trading' },
  {
    label: 'Index Strategies', icon: Activity,
    children: [
      { to: '/index-strategy/oi-lab', label: 'OI Lab (option X-ray)', element: <OILab />, needs: 'score' },
      { to: '/index-strategy/premium-pulse', label: 'Premium Pulse BTST', element: <PremiumPulse />, needs: 'trading' },
    ],
  },
  { to: '/history', icon: History, label: 'Trade History', element: <TradeHistory />, needs: 'trading' },
  { to: '/users', icon: UsersIcon, label: 'Users', element: <Users />, needs: 'admin' },
  { to: '/settings', icon: SettingsIcon, label: 'Settings', element: <Settings /> },
];

export const can = (user, section) =>
  !section || (section === 'admin' ? user.is_admin : user.sections.includes(section));

export const navFor = (user) => NAV
  .map((item) => (item.children ? { ...item, children: item.children.filter((c) => can(user, c.needs)) } : item))
  .filter((item) => (item.children ? item.children.length > 0 : can(user, item.needs)));

export const pagesFor = (user) => navFor(user).flatMap((item) => item.children || [item]);
