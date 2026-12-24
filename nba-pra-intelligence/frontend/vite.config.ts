import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  build: { assetsInlineLimit: 0 },  // the page's security policy blocks inlined fonts
  server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
})
