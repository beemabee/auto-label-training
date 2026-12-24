import { defineConfig } from 'vite'
export default defineConfig({
  server: {
    proxy: {
      '/api': { target: 'http://127.0.0.1:' + (process.env.ALT_PORT || 8000), changeOrigin: true },
    },
  },
})
