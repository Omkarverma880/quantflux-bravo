import React, { createContext, useContext, useEffect, useState } from 'react';
import { api } from './api';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);

  useEffect(() => {
    api.getMe()
      .then((r) => (r.signed_in ? setUser(r.user) : window.location.replace('/')))
      .catch(() => window.location.replace('/'));
  }, []);

  const logout = async () => {
    await api.appLogout();
    window.location.replace('/');
  };

  if (!user) return null;
  return <AuthContext.Provider value={{ user, logout }}>{children}</AuthContext.Provider>;
}

export const useAuth = () => useContext(AuthContext);
