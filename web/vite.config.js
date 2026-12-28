import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      // Адрес системы меняется переменной окружения DOZOR_DEV_API_TARGET.
      // Ответ передаётся потоком (нужно для будущего /api/stream).
      '/api': {
        target: process.env.DOZOR_DEV_API_TARGET || 'http://vkr-dozor.ru',
        changeOrigin: true,
      },
      // Изображения планов отдаёт nginx
      '/plans': {
        target: process.env.DOZOR_DEV_API_TARGET || 'http://vkr-dozor.ru',
        changeOrigin: true,
      },
    },
  },
})
