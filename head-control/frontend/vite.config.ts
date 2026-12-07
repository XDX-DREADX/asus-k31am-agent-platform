import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const host = process.env.TAURI_DEV_HOST;

export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: {
    port: 5173,
    strictPort: true,
    host: host || false,
    proxy: {
      '/api': {
        target: process.env.VITE_HUB_PROXY_TARGET || 'http://127.0.0.1:8765',
        changeOrigin: true,
      },
      '/ws': {
        target: process.env.VITE_HUB_WS_TARGET || 'ws://127.0.0.1:8765',
        ws: true,
      },
    },
  },
  envPrefix: ['VITE_', 'TAURI_ENV_*'],
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    target: process.env.TAURI_ENV_PLATFORM === 'windows' ? 'chrome105' : 'safari14',
    sourcemap: false,
  },
});
