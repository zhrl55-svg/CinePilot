import React from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';
import { App } from './App';

const token = import.meta.env.VITE_API_TOKEN as string | undefined;

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App getAuthToken={() => token || ''} />
  </React.StrictMode>,
);
