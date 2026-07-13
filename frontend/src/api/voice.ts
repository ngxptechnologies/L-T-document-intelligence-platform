import { api } from './client'

export interface VoiceStatus {
  available: boolean
  reason?: string
  stt_model?: string
  tts_model?: string
  lang?: string
  device?: string
}

export const voiceApi = {
  // Whether the backend has the voice models available (never loads them).
  status: () => api.get<VoiceStatus>('/voice/status').then((r) => r.data),

  // Speech → text. Sends the browser recording; returns the transcript.
  transcribe: (audio: Blob, filename = 'recording.webm') => {
    const form = new FormData()
    form.append('audio', audio, filename)
    return api
      .post<{ text: string; lang: string }>('/voice/transcribe', form, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
      .then((r) => r.data)
  },

  // Text → speech. Returns a WAV Blob (playable via an <audio> element / object URL).
  // `projectId`, when given, resolves to that project's chosen voice (falls back to the
  // global default if the project has none set).
  synthesize: (text: string, lang?: string, projectId?: string) =>
    api
      .post('/voice/synthesize', { text, lang, project_id: projectId }, { responseType: 'blob' })
      .then((r) => r.data as Blob),
}
