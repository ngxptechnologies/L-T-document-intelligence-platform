import axios from 'axios'
import { useAuthStore } from '@/store/auth'

const BASE_URL = import.meta.env.VITE_API_URL ?? '/api/v1'

export const api = axios.create({ baseURL: BASE_URL })

api.interceptors.request.use((config) => {
  const token = useAuthStore.getState().token
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

api.interceptors.response.use(
  (res) => res,
  (err) => {
    if (err.response?.status === 401) {
      useAuthStore.getState().logout()
      window.location.href = '/login'
      return Promise.reject(err)
    }
    // Sanitize error detail — cap length so backend internals don't flood the UI
    const detail = err.response?.data?.detail
    if (detail && typeof detail === 'string' && detail.length > 200) {
      err.response.data.detail = detail.slice(0, 200) + '…'
    }
    return Promise.reject(err)
  },
)

// Helper to extract a clean user-facing error message
export function getErrorMessage(err: unknown, fallback = 'Something went wrong. Please try again.'): string {
  const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail
  if (detail && typeof detail === 'string') return detail
  return fallback
}
