import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { Clock } from 'lucide-react';
import { api } from './api';
import { LogoFull } from './components/QuantFluxLogo';

const AuthContext = createContext(null);

function Waiting({ user, logout }) {
  return (
    <div className="min-h-screen flex items-center justify-center p-4">
      <div className="card w-full max-w-md text-center space-y-4">
        <div className="flex justify-center"><LogoFull height={32} /></div>
        <Clock className="w-8 h-8 text-yellow-400 mx-auto" />
        <h1 className="text-lg font-bold text-white">Your account is waiting for approval</h1>
        <p className="text-sm text-gray-400">
          You are signed in as <b className="text-gray-200">{user.username}</b>. This page opens by itself once you are approved.
        </p>
        <button onClick={logout} className="btn-secondary text-sm">Sign out</button>
      </div>
    </div>
  );
}

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);

  const load = useCallback(() => api.getMe()
    .then((r) => (r.signed_in ? setUser(r.user) : window.location.replace('/'))), []);
  useEffect(() => { load().catch(() => window.location.replace('/')); }, [load]);

  // The server refused something: the admin may have just changed what this person can see.
  useEffect(() => {
    const again = () => load().catch(() => {});
    window.addEventListener('access_refused', again);
    return () => window.removeEventListener('access_refused', again);
  }, [load]);

  const waiting = !!user && user.status !== 'approved';
  useEffect(() => {
    if (!waiting) return undefined;
    const t = setInterval(() => load().catch(() => {}), 30000);
    return () => clearInterval(t);
  }, [waiting, load]);

  const logout = async () => {
    await api.appLogout();
    window.location.replace('/');
  };

  if (!user) return null;
  if (waiting) return <Waiting user={user} logout={logout} />;
  return <AuthContext.Provider value={{ user, logout }}>{children}</AuthContext.Provider>;
}

export const useAuth = () => useContext(AuthContext);
