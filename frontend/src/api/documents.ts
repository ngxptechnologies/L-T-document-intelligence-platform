import { api } from './client'
import { useAuthStore } from '@/store/auth'

export interface Document {
  id: string
  name: string
  kb_id: string
  size: number
  type: string
  status: string
  chunk_count: number
  progress: number
  message: string
  created_at: string
}

export const documentsApi = {
  list: (projectId: string) =>
    api.get<Document[]>(`/projects/${projectId}/documents`).then((r) => r.data),

  upload: (projectId: string, file: File, parserId?: string) => {
    const form = new FormData()
    form.append('file', file)
    if (parserId) form.append('parser_id', parserId)
    return api.post<Document>(`/projects/${projectId}/documents`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }).then((r) => r.data)
  },

  status: (projectId: string, docId: string) =>
    api.get(`/projects/${projectId}/documents/${docId}/status`).then((r) => r.data),

  reparse: (projectId: string, docId: string) =>
    api.post(`/projects/${projectId}/documents/${docId}/reparse`).then((r) => r.data),

  delete: (projectId: string, docId: string) =>
    api.delete(`/projects/${projectId}/documents/${docId}`),

  // A plain <a href> to this endpoint fails with "Not authenticated" — the browser navigates
  // without attaching the JWT header. Fetch the file with the auth header instead and trigger
  // the download from a blob.
  download: async (projectId: string, docId: string, filename: string) => {
    const token = useAuthStore.getState().token
    const res = await fetch(`/api/v1/projects/${projectId}/documents/${docId}/download`, {
      headers: { Authorization: `Bearer ${token}` },
    })
    if (!res.ok) throw new Error(`Download failed (HTTP ${res.status})`)
    const blob = await res.blob()
    const url = window.URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.URL.revokeObjectURL(url)
  },
}
