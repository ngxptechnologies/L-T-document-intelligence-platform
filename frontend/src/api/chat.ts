import { api } from './client'
import { useAuthStore } from '@/store/auth'

export interface ChatSession {
  id: string
  title: string
  project_ids: string[]
  message_count: number
  created_at: string
  updated_at: string
}

export interface Source {
  id: string
  content: string
  document_id: string
  document_name: string
  similarity: number
}

export interface References {
  total: number
  sources: Source[]
  doc_aggs: Array<{ document_id: string; document_name: string; chunk_count: number }>
}

export interface Message {
  role: 'user' | 'assistant'
  content: string
  reference?: References
}

export const chatApi = {
  createSession: (projectIds: string | string[], title?: string) => {
    const ids = Array.isArray(projectIds) ? projectIds : [projectIds]
    return api.post<ChatSession>('/chat/sessions', { project_ids: ids, title }).then((r) => r.data)
  },

  listSessions: () =>
    api.get<ChatSession[]>('/chat/sessions').then((r) => r.data),

  getSession: (sessionId: string) =>
    api.get<ChatSession & { messages: Message[] }>(`/chat/sessions/${sessionId}`).then((r) => r.data),

  renameSession: (sessionId: string, title: string) =>
    api.put<ChatSession>(`/chat/sessions/${sessionId}`, { title }).then((r) => r.data),

  deleteSession: (sessionId: string) =>
    api.delete(`/chat/sessions/${sessionId}`),

  streamMessage: (sessionId: string, message: string, onDelta: (text: string) => void, onDone: (full: string, refs: References) => void, onError: (msg: string) => void) => {
    const token = useAuthStore.getState().token
    const url = `/api/v1/chat/sessions/${sessionId}/messages`
    const ctrl = new AbortController()

    fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ message, stream: true }),
      signal: ctrl.signal,
    }).then(async (res) => {
      if (!res.ok) { onError(`HTTP ${res.status}`); return }
      const reader = res.body!.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n')
        buffer = lines.pop() ?? ''
        for (const line of lines) {
          if (!line.startsWith('data: ')) continue
          const data = line.slice(6).trim()
          if (data === '[DONE]') continue
          try {
            const payload = JSON.parse(data)
            if (payload.type === 'delta') onDelta(payload.content)
            if (payload.type === 'done') onDone(payload.answer, payload.references ?? {})
            if (payload.type === 'error') onError(payload.error ?? payload.content ?? 'Unknown error')
          } catch { /* ignore parse errors */ }
        }
      }
    }).catch((e) => { if (e.name !== 'AbortError') onError(String(e)) })

    return () => ctrl.abort()
  },

  downloadReport: async (sessionId: string, format: 'docx' | 'pdf' = 'docx') => {
    const token = useAuthStore.getState().token
    const res = await fetch(`/api/v1/reports/session/${sessionId}?format=${format}`, {
      headers: { Authorization: `Bearer ${token}` },
    })
    if (!res.ok) throw new Error(`Download failed (HTTP ${res.status})`)
    const blob = await res.blob()
    const url = window.URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `chat-report-${sessionId}.${format}`
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.URL.revokeObjectURL(url)
  },
}
