import { useState, useEffect, useRef } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import rehypeRaw from 'rehype-raw'   // render inline HTML like <br> (used inside markdown table cells)
import { chatApi, ChatSession, Message, References } from '@/api/chat'
import { voiceApi } from '@/api/voice'
import { getErrorMessage } from '@/api/client'
import { useAuthStore } from '@/store/auth'
import Layout from '@/components/Layout'

// ── helpers ────────────────────────────────────────────────────────────────

function Avatar({ role }: { role: 'user' | 'assistant' }) {
  const user = useAuthStore((s) => s.user)
  const initials = (user?.username ?? 'U')
    .split(/\s+/)
    .map((w) => w[0]?.toUpperCase())
    .slice(0, 2)
    .join('')

  if (role === 'user') {
    return (
      <div className="w-8 h-8 rounded-full bg-primary-600 flex items-center justify-center text-white text-xs font-bold flex-shrink-0">
        {initials}
      </div>
    )
  }
  return (
    <div className="w-8 h-8 rounded-full bg-slate-800 flex items-center justify-center flex-shrink-0">
      <svg className="w-4 h-4 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9.663 17h4.673M12 3v1m6.364 1.636l-.707.707M21 12h-1M4 12H3m3.343-5.657l-.707-.707m2.828 9.9a5 5 0 117.072 0l-.548.547A3.374 3.374 0 0014 18.469V19a2 2 0 11-4 0v-.531c0-.895-.356-1.754-.988-2.386l-.548-.547z" />
      </svg>
    </div>
  )
}

function TypingIndicator() {
  return (
    <div className="flex items-end gap-3">
      <Avatar role="assistant" />
      <div className="bg-white border border-slate-200 rounded-2xl rounded-bl-sm px-4 py-3 shadow-card">
        <div className="flex gap-1.5 items-center h-4">
          {[0, 1, 2].map((i) => (
            <span
              key={i}
              className="typing-dot w-2 h-2 rounded-full bg-slate-400"
            />
          ))}
        </div>
      </div>
    </div>
  )
}

function SourceCard({ src }: { src: References['sources'][number] }) {
  const [hovered, setHovered] = useState(false)
  return (
    <div
      className="bg-slate-50 border border-slate-200 rounded-xl p-3 relative"
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
    >
      <div className="flex items-center justify-between mb-1.5">
        <span className="flex items-center gap-1.5 text-xs font-semibold text-slate-600 truncate max-w-[200px]">
          <svg className="w-3.5 h-3.5 text-slate-400 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
          </svg>
          {src.document_name}
        </span>
        <span className="text-[10px] text-slate-400 bg-slate-100 px-1.5 py-0.5 rounded-md ml-2 flex-shrink-0">
          {Math.round(src.similarity * 100)}% match
        </span>
      </div>
      <p className="text-xs text-slate-600 leading-relaxed line-clamp-3">{src.content}</p>

      {hovered && (
        <div className="absolute left-0 right-0 top-full mt-1.5 z-50 bg-white border border-slate-200 rounded-xl p-3 shadow-modal animate-fade-in max-h-64 overflow-y-auto scrollbar-thin">
          <div className="flex items-center justify-between mb-1.5">
            <span className="flex items-center gap-1.5 text-xs font-semibold text-slate-700">
              <svg className="w-3.5 h-3.5 text-slate-400 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
              </svg>
              {src.document_name}
            </span>
            <span className="text-[10px] text-slate-400 bg-slate-100 px-1.5 py-0.5 rounded-md ml-2 flex-shrink-0">
              {Math.round(src.similarity * 100)}% match
            </span>
          </div>
          <p className="text-xs text-slate-700 leading-relaxed whitespace-pre-wrap">{src.content}</p>
        </div>
      )}
    </div>
  )
}

function ReferencesPanel({ refs }: { refs: References }) {
  const [open, setOpen] = useState(false)
  if (!refs || refs.total === 0) return null

  return (
    <div className="mt-2 ml-11">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-1.5 text-xs text-slate-500 hover:text-primary-600 transition-colors font-medium"
      >
        <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13.828 10.172a4 4 0 00-5.656 0l-4 4a4 4 0 105.656 5.656l1.102-1.101m-.758-4.899a4 4 0 005.656 0l4-4a4 4 0 00-5.656-5.656l-1.1 1.1" />
        </svg>
        {refs.total} source{refs.total !== 1 ? 's' : ''}
        <svg
          className={`w-3 h-3 transition-transform ${open ? 'rotate-180' : ''}`}
          fill="none" stroke="currentColor" viewBox="0 0 24 24"
        >
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.5} d="M19 9l-7 7-7-7" />
        </svg>
      </button>

      {open && (
        <div className="mt-2 space-y-2 animate-slide-up">
          {refs.sources.slice(0, 5).map((src, i) => (
            <SourceCard key={src.id || i} src={src} />
          ))}
          {refs.total > 5 && (
            <p className="text-xs text-slate-400 pl-1">+{refs.total - 5} more sources</p>
          )}
        </div>
      )}
    </div>
  )
}

interface LocalMessage extends Message {
  _refs?: References
}

// Historical messages store the raw (uncleaned) reference payload from the backend —
// mirrors api/routes/chat.py's _fmt_references so sources still show after reloading a session.
function normalizeRefs(raw: unknown): References | undefined {
  if (!raw || typeof raw !== 'object') return undefined
  const r = raw as Record<string, unknown>
  const chunks = Array.isArray(r.chunks) ? r.chunks : []
  const sources = chunks.map((c: Record<string, unknown>) => ({
    id: String(c.id ?? ''),
    content: String(c.content ?? ''),
    document_id: String(c.document_id ?? ''),
    document_name: String(c.document_name ?? ''),
    similarity: Number(c.similarity ?? 0),
  }))
  const docAggsRaw = Array.isArray(r.doc_aggs) ? r.doc_aggs : []
  const doc_aggs = docAggsRaw.map((d: Record<string, unknown>) => ({
    document_id: String(d.doc_id ?? d.document_id ?? ''),
    document_name: String(d.doc_name ?? d.document_name ?? ''),
    chunk_count: Number(d.count ?? d.chunk_count ?? 0),
  }))
  const total = typeof r.total === 'number' ? r.total : sources.length
  if (total === 0 && sources.length === 0) return undefined
  return { total, sources, doc_aggs }
}

// ── component ──────────────────────────────────────────────────────────────

export default function ChatPage() {
  const { projectId, sessionId } = useParams<{ projectId: string; sessionId?: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const bottomRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const cancelStreamRef = useRef<(() => void) | null>(null)

  const [messages, setMessages] = useState<LocalMessage[]>([])
  const [input, setInput] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [downloadingReport, setDownloadingReport] = useState<'docx' | 'pdf' | null>(null)
  const [downloadError, setDownloadError] = useState('')
  const [renamingId, setRenamingId] = useState<string | null>(null)
  const [renameValue, setRenameValue] = useState('')
  const [activeSession, setActiveSession] = useState<string | null>(sessionId ?? null)

  // ── Voice (STT + TTS) — additive; never changes the chat pipeline ──────────
  const [voiceAvailable, setVoiceAvailable] = useState(false)
  const [recording, setRecording] = useState(false)
  const [transcribing, setTranscribing] = useState(false)
  const [speaking, setSpeaking] = useState(false)
  const [recordSecs, setRecordSecs] = useState(0)
  const [voiceError, setVoiceError] = useState('')
  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const audioChunksRef = useRef<Blob[]>([])
  const micStreamRef = useRef<MediaStream | null>(null)
  const recordTimerRef = useRef<number | null>(null)
  const recordCancelledRef = useRef(false)
  const ttsAudioRef = useRef<HTMLAudioElement | null>(null)
  // Live mic-volume bars (real amplitude, not a decorative animation) for the recording UI.
  const VOICE_BAR_COUNT = 28
  const [voiceLevels, setVoiceLevels] = useState<number[]>(() => Array(VOICE_BAR_COUNT).fill(0.08))
  const audioCtxRef = useRef<AudioContext | null>(null)
  const analyserRef = useRef<AnalyserNode | null>(null)
  const levelRafRef = useRef<number | null>(null)

  // All sessions — filter to this project on client side
  const { data: allSessions = [] } = useQuery({
    queryKey: ['sessions'],
    queryFn: chatApi.listSessions,
  })

  // Bug fix: only show sessions that belong to this project
  const sessions = (allSessions as ChatSession[]).filter(
    (s) => s.project_ids?.includes(projectId!)
  )

  // Load session messages
  const { data: sessionData } = useQuery({
    queryKey: ['session', activeSession],
    queryFn: () => chatApi.getSession(activeSession!),
    enabled: !!activeSession,
  })

  useEffect(() => {
    if (sessionData?.messages) {
      setMessages(sessionData.messages.map((m): LocalMessage => ({
        ...m,
        _refs: m.role === 'assistant' ? normalizeRefs(m.reference) : undefined,
      })))
    }
  }, [sessionData])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, streaming])

  // Detect whether the backend has voice (STT/TTS) available — controls whether the mic shows.
  useEffect(() => {
    let cancelled = false
    voiceApi.status()
      .then((s) => { if (!cancelled) setVoiceAvailable(!!s.available) })
      .catch(() => { if (!cancelled) setVoiceAvailable(false) })
    return () => { cancelled = true }
  }, [])

  // Clean up mic + audio on unmount.
  useEffect(() => () => { releaseMic(); stopSpeaking() }, [])   // eslint-disable-line react-hooks/exhaustive-deps

  const newSessionMutation = useMutation({
    mutationFn: () => chatApi.createSession(projectId!, 'New Chat'),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ['sessions'] })
      setActiveSession(s.id)
      setMessages([])
      navigate(`/projects/${projectId}/chat/${s.id}`, { replace: true })
    },
  })

  const deleteSessionMutation = useMutation({
    mutationFn: (sid: string) => chatApi.deleteSession(sid),
    onSuccess: (_, sid) => {
      qc.invalidateQueries({ queryKey: ['sessions'] })
      if (activeSession === sid) {
        setActiveSession(null)
        setMessages([])
        navigate(`/projects/${projectId}/chat`, { replace: true })
      }
    },
  })

  const renameSessionMutation = useMutation({
    mutationFn: ({ sid, title }: { sid: string; title: string }) => chatApi.renameSession(sid, title),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['sessions'] })
      setRenamingId(null)
    },
  })

  // Core send — used by BOTH the text composer and the voice path. `speakReply` decides whether the
  // final answer is spoken aloud (true only when the user asked by voice). The chat pipeline itself
  // is identical in every case — voice just supplies the text and optionally speaks the result.
  function runSend(text: string, speakReply = false) {
    if (!text.trim() || streaming || !activeSession) return
    setStreaming(true)

    const userMsg: LocalMessage = { role: 'user', content: text }
    setMessages((prev) => [...prev, userMsg, { role: 'assistant', content: '' }])
    const assistantIdx = messages.length + 1

    let assistantContent = ''

    cancelStreamRef.current = chatApi.streamMessage(
      activeSession,
      text,
      (delta) => {
        assistantContent += delta
        setMessages((prev) => {
          const copy = [...prev]
          copy[assistantIdx] = { role: 'assistant', content: assistantContent }
          return copy
        })
      },
      (full, refs) => {
        setStreaming(false)
        // Prefer the server's final answer over the accumulated stream deltas. The backend applies
        // post-stream corrections to it — Verifier regeneration, corrective re-retrieval (CRAG-lite),
        // and the deterministic source-attribution guard — so the streamed draft can differ from the
        // authoritative final. Fall back to the streamed text only if the final is empty.
        const finalContent = (full && full.trim()) ? full : assistantContent
        setMessages((prev) => {
          const copy = [...prev]
          copy[assistantIdx] = { role: 'assistant', content: finalContent, _refs: refs }
          return copy
        })
        qc.invalidateQueries({ queryKey: ['sessions'] })
        if (speakReply && finalContent.trim()) speakAnswer(finalContent)
      },
      (err) => {
        setMessages((prev) => {
          const copy = [...prev]
          copy[assistantIdx] = { role: 'assistant', content: `Sorry, something went wrong: ${err}` }
          return copy
        })
        setStreaming(false)
      },
    )
  }

  function sendMessage() {
    if (!input.trim() || streaming || !activeSession) return
    const text = input.trim()
    setInput('')
    runSend(text, false)
  }

  // ── Voice: Text-to-Speech playback of the answer ───────────────────────────
  function stopSpeaking() {
    if (ttsAudioRef.current) {
      try { ttsAudioRef.current.pause() } catch { /* ignore */ }
      ttsAudioRef.current = null
    }
    setSpeaking(false)
  }

  async function speakAnswer(markdown: string) {
    try {
      stopSpeaking()
      setSpeaking(true)
      // Strip markdown so the spoken text is clean (no #, *, links, table pipes, code ticks).
      const clean = markdown
        .replace(/```[\s\S]*?```/g, ' ')
        .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
        .replace(/[#*_`>|~]/g, '')
        .replace(/\s+/g, ' ')
        .trim()
      if (!clean) { setSpeaking(false); return }
      const blob = await voiceApi.synthesize(clean, undefined, projectId)
      const url = URL.createObjectURL(blob)
      const audio = new Audio(url)
      ttsAudioRef.current = audio
      audio.onended = () => { setSpeaking(false); URL.revokeObjectURL(url) }
      audio.onerror = () => { setSpeaking(false); URL.revokeObjectURL(url) }
      await audio.play()
    } catch {
      setSpeaking(false)
    }
  }

  // ── Voice: recording (Speech-to-Text) ──────────────────────────────────────
  function stopLevelMeter() {
    if (levelRafRef.current) { cancelAnimationFrame(levelRafRef.current); levelRafRef.current = null }
    analyserRef.current = null
    if (audioCtxRef.current) {
      try { audioCtxRef.current.close() } catch { /* ignore */ }
      audioCtxRef.current = null
    }
    setVoiceLevels(Array(VOICE_BAR_COUNT).fill(0.08))
  }

  // Drives the waveform bars from the REAL microphone signal (not a decorative animation): reads
  // time-domain amplitude from a Web Audio AnalyserNode and buckets it into VOICE_BAR_COUNT bars,
  // so the visual genuinely reflects the user's voice/volume as they speak.
  function startLevelMeter(stream: MediaStream) {
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
    if (!AudioCtx) return
    const ctx = new AudioCtx()
    const source = ctx.createMediaStreamSource(stream)
    const analyser = ctx.createAnalyser()
    analyser.fftSize = 256
    analyser.smoothingTimeConstant = 0.75
    source.connect(analyser)
    audioCtxRef.current = ctx
    analyserRef.current = analyser
    const buf = new Uint8Array(analyser.frequencyBinCount)
    let frame = 0
    const tick = () => {
      if (!analyserRef.current) return
      frame++
      if (frame % 2 === 0) {  // ~30fps is plenty smooth and halves render pressure
        analyserRef.current.getByteTimeDomainData(buf)
        const bucketSize = Math.floor(buf.length / VOICE_BAR_COUNT) || 1
        const levels: number[] = []
        for (let i = 0; i < VOICE_BAR_COUNT; i++) {
          let sum = 0
          const start = i * bucketSize
          for (let j = start; j < start + bucketSize && j < buf.length; j++) {
            sum += Math.abs(buf[j] - 128)
          }
          const avg = sum / bucketSize / 128  // 0..1
          levels.push(Math.min(1, 0.08 + avg * 2.6))
        }
        setVoiceLevels(levels)
      }
      levelRafRef.current = requestAnimationFrame(tick)
    }
    levelRafRef.current = requestAnimationFrame(tick)
  }

  function releaseMic() {
    if (recordTimerRef.current) { clearInterval(recordTimerRef.current); recordTimerRef.current = null }
    if (micStreamRef.current) { micStreamRef.current.getTracks().forEach((t) => t.stop()); micStreamRef.current = null }
    mediaRecorderRef.current = null
    stopLevelMeter()
  }

  async function startRecording() {
    if (recording || transcribing || streaming || !activeSession) return
    setVoiceError('')
    stopSpeaking()
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      micStreamRef.current = stream
      const mr = new MediaRecorder(stream)
      audioChunksRef.current = []
      recordCancelledRef.current = false
      mr.ondataavailable = (e) => { if (e.data.size > 0) audioChunksRef.current.push(e.data) }
      mr.onstop = handleRecordingStop
      mr.start()
      mediaRecorderRef.current = mr
      startLevelMeter(stream)
      setRecording(true)
      setRecordSecs(0)
      recordTimerRef.current = window.setInterval(() => setRecordSecs((s) => s + 1), 1000)
    } catch {
      setVoiceError('Microphone access was denied or is unavailable.')
      releaseMic()
    }
  }

  function stopRecording(cancel = false) {
    recordCancelledRef.current = cancel
    const mr = mediaRecorderRef.current
    if (recordTimerRef.current) { clearInterval(recordTimerRef.current); recordTimerRef.current = null }
    setRecording(false)
    if (mr && mr.state !== 'inactive') mr.stop()   // fires handleRecordingStop
    else releaseMic()
  }

  async function handleRecordingStop() {
    const chunks = audioChunksRef.current
    audioChunksRef.current = []
    releaseMic()
    if (recordCancelledRef.current) { recordCancelledRef.current = false; return }
    const type = chunks[0]?.type || 'audio/webm'
    const blob = new Blob(chunks, { type })
    if (blob.size < 1200) { setVoiceError('That was too short — hold the mic and speak, then stop.'); return }
    setTranscribing(true)
    try {
      const { text } = await voiceApi.transcribe(blob)
      setTranscribing(false)
      const clean = (text || '').trim()
      if (clean.length < 1) { setVoiceError("Sorry, I couldn't catch that. Please try again."); return }
      runSend(clean, true)   // send through the normal pipeline AND speak the reply
    } catch (e) {
      setTranscribing(false)
      setVoiceError(getErrorMessage(e, 'Could not transcribe the recording.'))
    }
  }

  async function handleDownloadReport(format: 'docx' | 'pdf') {
    if (!activeSession || downloadingReport) return
    setDownloadError('')
    setDownloadingReport(format)
    try {
      await chatApi.downloadReport(activeSession, format)
    } catch (err) {
      setDownloadError(getErrorMessage(err, 'Failed to export report'))
    } finally {
      setDownloadingReport(null)
    }
  }

  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      sendMessage()
    }
  }

  function formatSessionTime(ts: string) {
    if (!ts) return ''
    try {
      const d = new Date(ts)
      const now = new Date()
      const diff = now.getTime() - d.getTime()
      if (diff < 60000) return 'just now'
      if (diff < 3600000) return `${Math.floor(diff / 60000)}m ago`
      if (diff < 86400000) return `${Math.floor(diff / 3600000)}h ago`
      return d.toLocaleDateString()
    } catch { return '' }
  }

  return (
    <Layout title="Chat">
      <div className="flex h-[calc(100vh-7.5rem)] gap-4">
        {/* ── Sidebar ── */}
        <div className="w-64 flex-shrink-0 flex flex-col bg-navy-800 rounded-2xl overflow-hidden shadow-lg">
          <div className="p-3 border-b border-slate-700/50">
            <button
              onClick={() => newSessionMutation.mutate()}
              disabled={newSessionMutation.isPending}
              className="w-full flex items-center justify-center gap-2 bg-primary-600 hover:bg-primary-500 text-white rounded-xl py-2.5 text-sm font-semibold transition-colors shadow-sm disabled:opacity-60"
            >
              {newSessionMutation.isPending ? (
                <svg className="w-4 h-4 animate-spin" fill="none" viewBox="0 0 24 24">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                </svg>
              ) : (
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.5} d="M12 4v16m8-8H4" />
                </svg>
              )}
              New Chat
            </button>
          </div>

          <div className="flex-1 overflow-y-auto scrollbar-thin py-2">
            {sessions.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-10 px-4 text-center">
                <svg className="w-8 h-8 text-slate-600 mb-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M8 10h.01M12 10h.01M16 10h.01M9 16H5a2 2 0 01-2-2V6a2 2 0 012-2h14a2 2 0 012 2v8a2 2 0 01-2 2h-5l-3 3v-3z" />
                </svg>
                <p className="text-slate-500 text-xs">No chats yet</p>
                <p className="text-slate-600 text-xs mt-0.5">Click New Chat to start</p>
              </div>
            ) : (
              sessions.map((s) => {
                const isRenaming = renamingId === s.id
                return (
                <div
                  key={s.id}
                  className={`mx-2 mb-1 rounded-xl transition-all group relative ${
                    activeSession === s.id
                      ? 'bg-primary-600/20 border border-primary-500/30'
                      : 'hover:bg-slate-700/50 border border-transparent'
                  }`}
                >
                  {isRenaming ? (
                    <div className="px-3 py-2.5">
                      <input
                        autoFocus
                        value={renameValue}
                        onChange={(e) => setRenameValue(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && renameValue.trim()) {
                            renameSessionMutation.mutate({ sid: s.id, title: renameValue.trim() })
                          } else if (e.key === 'Escape') {
                            setRenamingId(null)
                          }
                        }}
                        onBlur={() => {
                          if (renameValue.trim() && renameValue.trim() !== s.title) {
                            renameSessionMutation.mutate({ sid: s.id, title: renameValue.trim() })
                          } else {
                            setRenamingId(null)
                          }
                        }}
                        className="w-full bg-slate-900 border border-primary-500 rounded-lg px-2 py-1 text-sm text-white outline-none"
                      />
                    </div>
                  ) : (
                    <button
                      onClick={() => {
                        setActiveSession(s.id)
                        navigate(`/projects/${projectId}/chat/${s.id}`)
                      }}
                      className="w-full text-left px-3 py-2.5"
                    >
                      <div className={`text-sm truncate font-medium pr-10 ${activeSession === s.id ? 'text-white' : 'text-slate-300'}`}>
                        {s.title || 'Chat'}
                      </div>
                      <div className="flex items-center justify-between mt-0.5">
                        <span className="text-[10px] text-slate-500">
                          {s.message_count} messages
                        </span>
                        <span className="text-[10px] text-slate-600">
                          {formatSessionTime(s.updated_at)}
                        </span>
                      </div>
                    </button>
                  )}
                  {!isRenaming && (
                    <div className="absolute right-2 top-1/2 -translate-y-1/2 flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-all">
                      <button
                        onClick={(e) => {
                          e.stopPropagation()
                          setRenamingId(s.id)
                          setRenameValue(s.title || '')
                        }}
                        className="p-1 rounded text-slate-600 hover:text-white"
                        title="Rename chat"
                      >
                        <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" />
                        </svg>
                      </button>
                      <button
                        onClick={(e) => { e.stopPropagation(); deleteSessionMutation.mutate(s.id) }}
                        className="p-1 rounded text-slate-600 hover:text-red-400"
                        title="Delete chat"
                      >
                        <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                        </svg>
                      </button>
                    </div>
                  )}
                </div>
                )
              })
            )}
          </div>

          {/* Download buttons at sidebar bottom */}
          {activeSession && (
            <div className="p-3 border-t border-slate-700/50">
              {downloadError && (
                <p className="text-[10px] text-red-400 mb-1.5 px-1">{downloadError}</p>
              )}
              <div className="flex gap-1.5">
                <button
                  onClick={() => handleDownloadReport('docx')}
                  disabled={downloadingReport !== null}
                  className="flex-1 flex items-center justify-center gap-1.5 text-xs text-slate-400 hover:text-white py-2 rounded-xl hover:bg-slate-700/50 transition-colors disabled:opacity-50"
                  title="Export chat as Word document"
                >
                  {downloadingReport === 'docx' ? (
                    <svg className="w-3.5 h-3.5 animate-spin" fill="none" viewBox="0 0 24 24">
                      <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                      <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                    </svg>
                  ) : (
                    <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
                    </svg>
                  )}
                  Word
                </button>
                <button
                  onClick={() => handleDownloadReport('pdf')}
                  disabled={downloadingReport !== null}
                  className="flex-1 flex items-center justify-center gap-1.5 text-xs text-slate-400 hover:text-white py-2 rounded-xl hover:bg-slate-700/50 transition-colors disabled:opacity-50"
                  title="Export chat as PDF document"
                >
                  {downloadingReport === 'pdf' ? (
                    <svg className="w-3.5 h-3.5 animate-spin" fill="none" viewBox="0 0 24 24">
                      <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                      <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                    </svg>
                  ) : (
                    <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
                    </svg>
                  )}
                  PDF
                </button>
              </div>
            </div>
          )}
        </div>

        {/* ── Chat area ── */}
        <div className="flex-1 flex flex-col bg-white rounded-2xl border border-slate-200 shadow-card overflow-hidden">
          {!activeSession ? (
            /* Empty state */
            <div className="flex-1 flex flex-col items-center justify-center text-center p-8">
              <div className="w-20 h-20 rounded-2xl bg-slate-50 border-2 border-dashed border-slate-200 flex items-center justify-center mb-5">
                <svg className="w-10 h-10 text-slate-300" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M8 10h.01M12 10h.01M16 10h.01M9 16H5a2 2 0 01-2-2V6a2 2 0 012-2h14a2 2 0 012 2v8a2 2 0 01-2 2h-5l-3 3v-3z" />
                </svg>
              </div>
              <h3 className="text-slate-700 font-semibold text-lg">Ask your documents anything</h3>
              <p className="text-slate-400 text-sm mt-1.5 max-w-xs">
                Start a new chat to query your project documents with AI-powered search and generation.
              </p>
              <button
                onClick={() => newSessionMutation.mutate()}
                disabled={newSessionMutation.isPending}
                className="mt-5 bg-primary-600 hover:bg-primary-700 text-white px-5 py-2.5 rounded-xl text-sm font-semibold transition-colors shadow-sm"
              >
                Start new chat
              </button>
            </div>
          ) : (
            <>
              {/* Chat header */}
              <div className="flex items-center justify-between px-5 py-3.5 border-b border-slate-100">
                <div className="flex items-center gap-2">
                  <div className="w-2 h-2 rounded-full bg-emerald-500" />
                  <span className="text-sm font-semibold text-slate-700">
                    {sessions.find((s) => s.id === activeSession)?.title || 'Chat'}
                  </span>
                </div>
                <div className="text-xs text-slate-400">
                  {messages.filter((m) => m.role === 'user').length} questions asked
                </div>
              </div>

              {/* Messages */}
              <div className="flex-1 overflow-y-auto scrollbar-thin p-5 space-y-6">
                {messages.length === 0 && !streaming && (
                  <div className="flex items-start gap-3">
                    <Avatar role="assistant" />
                    <div className="bg-slate-50 border border-slate-200 rounded-2xl rounded-bl-sm px-4 py-3 max-w-[80%] shadow-card">
                      <p className="text-sm text-slate-700">
                        Hello! I'm the L&T Files Assistant. Ask me anything about your project documents — I'll search through them and provide accurate answers with source references.
                      </p>
                    </div>
                  </div>
                )}

                {messages.map((msg, i) => (
                  <div key={i} className={`flex items-end gap-3 ${msg.role === 'user' ? 'flex-row-reverse' : ''} animate-fade-in`}>
                    <Avatar role={msg.role} />
                    <div className={`max-w-[78%] ${msg.role === 'user' ? 'items-end' : 'items-start'} flex flex-col`}>
                      <div className={`rounded-2xl px-4 py-3 text-sm shadow-card ${
                        msg.role === 'user'
                          ? 'bg-primary-600 text-white rounded-br-sm'
                          : 'bg-white border border-slate-200 text-slate-800 rounded-bl-sm'
                      }`}>
                        {msg.role === 'assistant' ? (
                          msg.content ? (
                            <div className="chat-prose">
                              <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeRaw]}>{msg.content}</ReactMarkdown>
                            </div>
                          ) : (
                            streaming && i === messages.length - 1
                              ? <span className="inline-block w-0.5 h-4 bg-slate-400 animate-pulse" />
                              : null
                          )
                        ) : (
                          <p className="whitespace-pre-wrap leading-relaxed">{msg.content}</p>
                        )}
                      </div>
                      {/* References */}
                      {msg.role === 'assistant' && msg._refs && msg._refs.total > 0 && (
                        <ReferencesPanel refs={msg._refs} />
                      )}
                    </div>
                  </div>
                ))}

                {streaming && messages[messages.length - 1]?.content === '' && <TypingIndicator />}
                <div ref={bottomRef} />
              </div>

              {/* Input area */}
              <div className="border-t border-slate-100 p-4 bg-white">
                {/* Speaking-aloud indicator (TTS playback of a voice answer) */}
                {speaking && (
                  <div className="flex items-center gap-2 mb-2 pl-1">
                    <span className="flex items-center gap-1.5 text-xs font-medium text-primary-600">
                      <svg className="w-3.5 h-3.5 animate-pulse" fill="currentColor" viewBox="0 0 24 24">
                        <path d="M3 10v4a1 1 0 001 1h3l4 4V5L7 9H4a1 1 0 00-1 1zm13.5 2a4.5 4.5 0 00-2.5-4.03v8.06A4.5 4.5 0 0016.5 12z" />
                      </svg>
                      Speaking…
                    </span>
                    <button onClick={stopSpeaking} className="text-xs text-slate-400 hover:text-primary-600 underline">Stop</button>
                  </div>
                )}

                {recording ? (
                  /* ── Minimal recording pill — blue accent, live mic-volume waveform ── */
                  <div className="flex items-center gap-3 bg-slate-50 border border-slate-200 rounded-full pl-4 pr-2 py-2.5">
                    <span className="relative flex h-2.5 w-2.5 flex-shrink-0">
                      <span className="animate-pulse absolute inline-flex h-full w-full rounded-full bg-primary-400 opacity-60" />
                      <span className="relative inline-flex rounded-full h-2.5 w-2.5 bg-primary-500" />
                    </span>
                    <div className="flex items-center gap-[2.5px] h-5 flex-1 min-w-0 overflow-hidden">
                      {voiceLevels.map((lvl, i) => (
                        <span
                          key={i}
                          className="w-[2.5px] bg-primary-400 rounded-full flex-shrink-0 transition-[height] duration-75 ease-out"
                          style={{ height: `${Math.round(4 + lvl * 16)}px` }}
                        />
                      ))}
                    </div>
                    <span className="text-sm text-slate-500 tabular-nums flex-shrink-0">
                      {Math.floor(recordSecs / 60)}:{String(recordSecs % 60).padStart(2, '0')}
                    </span>
                    <div className="flex items-center gap-1.5 flex-shrink-0">
                      <button
                        onClick={() => stopRecording(true)}
                        title="Cancel"
                        className="p-1.5 rounded-full text-slate-400 hover:bg-slate-200 hover:text-slate-600 transition-all"
                      >
                        <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                        </svg>
                      </button>
                      <button
                        onClick={() => stopRecording(false)}
                        title="Done — send"
                        className="p-1.5 rounded-full bg-primary-600 hover:bg-primary-700 text-white shadow-sm transition-all"
                      >
                        <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.5} d="M5 13l4 4L19 7" />
                        </svg>
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="flex gap-2 items-end">
                    <div className="flex-1 relative">
                      <textarea
                        ref={inputRef}
                        value={input}
                        onChange={(e) => {
                          setInput(e.target.value)
                          e.target.style.height = 'auto'
                          e.target.style.height = `${Math.min(e.target.scrollHeight, 128)}px`
                        }}
                        onKeyDown={handleKeyDown}
                        disabled={streaming || transcribing}
                        rows={1}
                        placeholder={transcribing ? 'Transcribing your voice…' : 'Ask anything about the project documents…'}
                        className="w-full border border-slate-200 bg-slate-50 rounded-xl px-4 py-3 text-sm text-slate-900 placeholder-slate-400 resize-none focus:ring-2 focus:ring-primary-500 focus:border-transparent outline-none max-h-32 overflow-y-auto scrollbar-thin disabled:opacity-50 transition-all"
                      />
                    </div>
                    {/* Mic button — only when the backend reports voice available */}
                    {voiceAvailable && (
                      <button
                        onClick={startRecording}
                        disabled={streaming || transcribing}
                        className="flex-shrink-0 p-3 rounded-xl border border-slate-200 text-slate-600 hover:bg-slate-100 hover:text-primary-600 disabled:opacity-40 transition-all"
                        title="Record a voice message"
                      >
                        {transcribing ? (
                          <svg className="w-4 h-4 animate-spin" fill="none" viewBox="0 0 24 24">
                            <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                            <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.4 0 0 5.4 0 12h4z" />
                          </svg>
                        ) : (
                          <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 1a3 3 0 00-3 3v8a3 3 0 006 0V4a3 3 0 00-3-3z" />
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 10v2a7 7 0 01-14 0v-2M12 19v4M8 23h8" />
                          </svg>
                        )}
                      </button>
                    )}
                    <button
                      onClick={streaming ? () => { cancelStreamRef.current?.(); setStreaming(false) } : sendMessage}
                      disabled={!streaming && !input.trim()}
                      className={`flex-shrink-0 p-3 rounded-xl transition-all shadow-sm ${
                        streaming
                          ? 'bg-red-500 hover:bg-red-600 text-white'
                          : 'bg-primary-600 hover:bg-primary-700 disabled:opacity-40 text-white hover:shadow-md'
                      }`}
                      title={streaming ? 'Stop generation' : 'Send message'}
                    >
                      {streaming ? (
                        <svg className="w-4 h-4" fill="currentColor" viewBox="0 0 24 24">
                          <rect x="6" y="6" width="12" height="12" rx="2" />
                        </svg>
                      ) : (
                        <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 19l9 2-9-18-9 18 9-2zm0 0v-8" />
                        </svg>
                      )}
                    </button>
                  </div>
                )}
                <p className="text-[11px] text-slate-400 mt-2 pl-1">
                  <kbd className="px-1 py-0.5 bg-slate-100 border border-slate-200 rounded text-[10px] font-mono">Enter</kbd> to send ·{' '}
                  <kbd className="px-1 py-0.5 bg-slate-100 border border-slate-200 rounded text-[10px] font-mono">Shift+Enter</kbd> for newline
                  {voiceAvailable && !recording && <span className="ml-2 text-slate-400">· tap the mic to speak</span>}
                  {streaming && <span className="ml-2 text-red-400">● Generating…</span>}
                  {voiceError && <span className="ml-2 text-red-500">{voiceError}</span>}
                </p>
              </div>
            </>
          )}
        </div>
      </div>
    </Layout>
  )
}
