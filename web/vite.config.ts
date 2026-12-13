import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// In dev, /api/* is proxied to the FastAPI backend with the /api prefix stripped.
// In production, nginx (see nginx.conf) does the same.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    // cytoscape + react-markdown make one ~1 MB bundle; fine for an internal tool.
    chunkSizeWarningLimit: 1500,
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.VITE_API_TARGET ?? 'http://localhost:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})
