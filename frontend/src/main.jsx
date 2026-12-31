import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { ThemeProvider } from './ThemeContext';
import { AuthProvider } from './AuthContext';
import { ToastProvider } from './ToastContext';
import Layout from './components/Layout';
import Dashboard from './pages/Dashboard';
import OILab from './pages/OILab';
import PremiumPulse from './pages/PremiumPulse';
import TradeHistory from './pages/TradeHistory';
import Settings from './pages/Settings';
import './index.css';

ReactDOM.createRoot(document.getElementById('root')).render(
  <BrowserRouter>
    <ThemeProvider>
      <AuthProvider>
        <ToastProvider>
          <Routes>
            <Route element={<Layout />}>
              <Route path="/dashboard" element={<Dashboard />} />
              <Route path="/index-strategy/oi-lab" element={<OILab />} />
              <Route path="/index-strategy/premium-pulse" element={<PremiumPulse />} />
              <Route path="/history" element={<TradeHistory />} />
              <Route path="/settings" element={<Settings />} />
              <Route path="*" element={<Navigate to="/dashboard" replace />} />
            </Route>
          </Routes>
        </ToastProvider>
      </AuthProvider>
    </ThemeProvider>
  </BrowserRouter>
);
