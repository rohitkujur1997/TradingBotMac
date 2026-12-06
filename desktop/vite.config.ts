import { defineConfig } from 'vite'
export default defineConfig({server: {proxy: {'/api': process.env.BINOCULAR_DEV_BACKEND ?? 'http://127.0.0.1:8765'}}})
