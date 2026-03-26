import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      '/api': 'http://localhost:8000'  // проксирует API на FastAPI при dev
    }
  },
  build: {
    outDir: '../client_dist'  // билд рядом с server.py
  }
})