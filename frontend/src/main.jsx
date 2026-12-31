import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { ThemeProvider } from './ThemeContext';
import { AuthProvider, useAuth } from './AuthContext';
import { ToastProvider } from './ToastContext';
import Layout from './components/Layout';
import { pagesFor } from './pages';
import './index.css';

function Pages() {
  const pages = pagesFor(useAuth().user);
  return (
    <Routes>
      <Route element={<Layout />}>
        {pages.map((p) => <Route key={p.to} path={p.to} element={p.element} />)}
        <Route path="*" element={<Navigate to={pages[0].to} replace />} />
      </Route>
    </Routes>
  );
}

ReactDOM.createRoot(document.getElementById('root')).render(
  <BrowserRouter>
    <ThemeProvider>
      <AuthProvider>
        <ToastProvider>
          <Pages />
        </ToastProvider>
      </AuthProvider>
    </ThemeProvider>
  </BrowserRouter>
);
