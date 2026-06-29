import { useState, useEffect, useRef } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { chatApi, ChatSession, Message } from '@/api/chat'
import Layout from '@/components/Layout'

export default function ChatPage() {
  const { projectId, sessionId } = useParams<{ projectId: string; sessionId?: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const bottomRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const cancelStreamRef = useRef<(() => void) | null>(null)

  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [activeSession, setActiveSession] = useState<string | null>(sessionId ?? null)

  // Sessions list
  const { data: sessions = [] } = useQuery({
    queryKey: ['sessions', projectId],
    queryFn: () => chatApi.listSessions(projectId),
  })

  // Load session messages
  const { data: sessionData } = useQuery({
    queryKey: ['session', activeSession],
    queryFn: () => chatApi.getSession(activeSession!),
    enabled: !!activeSession,
  })

  useEffect(() => {
    if (sessionData?.messages) setMessages(sessionData.messages)
  }, [sessionData])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  const newSessionMutation = useMutation({
    mutationFn: () => chatApi.createSession(projectId!, 'New Chat'),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ['sessions', projectId] })
      setActiveSession(s.id)
      setMessages([])
      navigate(`/projects/${projectId}/chat/${s.id}`, { replace: true })
    },
  })

  function sendMessage() {
    if (!input.trim() || streaming || !activeSession) return
    const userMsg: Message = { role: 'user', content: input.trim() }
    setMessages((prev) => [...prev, userMsg])
    const sentInput = input.trim()
    setInput('')
    setStreaming(true)

    let assistantContent = ''
    const assistantIdx = messages.length + 1

    setMessages((prev) => [...prev, { role: 'assistant', content: '' }])

    cancelStreamRef.current = chatApi.streamMessage(
      activeSession,
      sentInput,
      (delta) => {
        assistantContent += delta
        setMessages((prev) => {
          const copy = [...prev]
          copy[assistantIdx] = { role: 'assistant', content: assistantContent }
          return copy
        })
      },
      (_full, _refs) => {
        setStreaming(false)
        qc.invalidateQueries({ queryKey: ['sessions', projectId] })
      },
      (err) => {
        setMessages((prev) => {
          const copy = [...prev]
          copy[assistantIdx] = { role: 'assistant', content: `Error: ${err}` }
          return copy
        })
        setStreaming(false)
      },
    )
  }

  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      sendMessage()
    }
  }

  return (
    <Layout title="Chat">
      <div className="flex h-[calc(100vh-7rem)] gap-4">
        {/* Sidebar — sessions */}
        <div className="w-64 flex-shrink-0 flex flex-col bg-white rounded-xl border border-gray-200 shadow-sm overflow-hidden">
          <div className="p-3 border-b border-gray-100">
            <button
              onClick={() => newSessionMutation.mutate()}
              disabled={newSessionMutation.isPending}
              className="w-full bg-primary-600 hover:bg-primary-700 text-white rounded-lg py-2 text-sm font-medium transition-colors"
            >
              + New Chat
            </button>
          </div>
          <div className="flex-1 overflow-y-auto scrollbar-thin">
            {(sessions as ChatSession[]).map((s) => (
              <button
                key={s.id}
                onClick={() => {
                  setActiveSession(s.id)
                  navigate(`/projects/${projectId}/chat/${s.id}`)
                }}
                className={`w-full text-left px-3 py-2.5 text-sm transition-colors border-b border-gray-50 ${
                  activeSession === s.id ? 'bg-primary-50 text-primary-700 font-medium' : 'text-gray-600 hover:bg-gray-50'
                }`}
              >
                <div className="truncate">{s.title || 'Chat'}</div>
                <div className="text-xs text-gray-400 mt-0.5">{s.message_count} messages</div>
              </button>
            ))}
            {sessions.length === 0 && (
              <p className="text-center text-gray-400 text-xs py-6">No chats yet</p>
            )}
          </div>
        </div>

        {/* Chat area */}
        <div className="flex-1 flex flex-col bg-white rounded-xl border border-gray-200 shadow-sm overflow-hidden">
          {!activeSession ? (
            <div className="flex-1 flex flex-col items-center justify-center text-gray-400">
              <svg className="w-16 h-16 mb-3 text-gray-200" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M8 10h.01M12 10h.01M16 10h.01M9 16H5a2 2 0 01-2-2V6a2 2 0 012-2h14a2 2 0 012 2v8a2 2 0 01-2 2h-5l-3 3v-3z" />
              </svg>
              <p className="font-medium">Start a new chat</p>
              <p className="text-sm mt-1">Click "New Chat" to begin asking questions</p>
            </div>
          ) : (
            <>
              {/* Messages */}
              <div className="flex-1 overflow-y-auto scrollbar-thin p-4 space-y-4">
                {messages.map((msg, i) => (
                  <div key={i} className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                    <div className={`max-w-[75%] rounded-2xl px-4 py-3 text-sm ${
                      msg.role === 'user'
                        ? 'bg-primary-600 text-white rounded-br-sm'
                        : 'bg-gray-100 text-gray-800 rounded-bl-sm'
                    }`}>
                      {msg.role === 'assistant' ? (
                        <div className="prose prose-sm max-w-none">
                          <ReactMarkdown remarkPlugins={[remarkGfm]}>
                            {msg.content || (streaming && i === messages.length - 1 ? '▋' : '')}
                          </ReactMarkdown>
                        </div>
                      ) : (
                        <p className="whitespace-pre-wrap">{msg.content}</p>
                      )}
                    </div>
                  </div>
                ))}
                <div ref={bottomRef} />
              </div>

              {/* Input */}
              <div className="border-t border-gray-100 p-3">
                <div className="flex gap-2 items-end">
                  <textarea
                    ref={inputRef}
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    onKeyDown={handleKeyDown}
                    disabled={streaming}
                    rows={1}
                    placeholder="Ask anything about the project documents… (Enter to send)"
                    className="flex-1 border border-gray-300 rounded-xl px-4 py-2.5 text-sm resize-none focus:ring-2 focus:ring-primary-500 focus:border-transparent outline-none max-h-32 overflow-y-auto scrollbar-thin disabled:opacity-50"
                    style={{ height: 'auto' }}
                    onInput={(e) => {
                      const t = e.currentTarget
                      t.style.height = 'auto'
                      t.style.height = `${Math.min(t.scrollHeight, 128)}px`
                    }}
                  />
                  <div className="flex flex-col gap-1">
                    <button
                      onClick={sendMessage}
                      disabled={!input.trim() || streaming}
                      className="bg-primary-600 hover:bg-primary-700 disabled:opacity-40 text-white rounded-xl p-2.5 transition-colors"
                    >
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 19l9 2-9-18-9 18 9-2zm0 0v-8" />
                      </svg>
                    </button>
                    <button
                      onClick={() => chatApi.downloadReport(activeSession, 'docx')}
                      title="Download report"
                      className="text-gray-400 hover:text-primary-600 rounded-xl p-2.5 hover:bg-primary-50 transition-colors"
                    >
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
                      </svg>
                    </button>
                  </div>
                </div>
                <p className="text-xs text-gray-400 mt-1.5 pl-1">Shift+Enter for new line • Download button exports chat as Word</p>
              </div>
            </>
          )}
        </div>
      </div>
    </Layout>
  )
}
