import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The API only accepts requests from port 5173, so fail rather than pick another
export default defineConfig({ plugins: [react()], server: { port: 5173, strictPort: true } });
