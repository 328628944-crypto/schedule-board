import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  base: '/',
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:5188',
        changeOrigin: true,
      },
      '/sse': {
        target: 'http://localhost:5188',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
  },
})
