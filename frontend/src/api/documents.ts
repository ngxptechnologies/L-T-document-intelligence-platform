import { api } from './client'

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

  downloadUrl: (projectId: string, docId: string) =>
    `/api/v1/projects/${projectId}/documents/${docId}/download`,
}
