import { useEffect, useRef, useState } from 'react'

// Must mirror backend/api/services/voice_service.py VOICE_CATALOG (id = Piper voice name).
export const VOICE_CATALOG = [
  { id: 'en_US-ryan-medium', name: 'Leo', gender: 'male' as const, sample: '/voice-samples/leo.mp3' },
  { id: 'en_GB-alan-medium', name: 'Noah', gender: 'male' as const, sample: '/voice-samples/noah.mp3' },
  { id: 'en_US-lessac-high', name: 'Aira', gender: 'female' as const, sample: '/voice-samples/aira.mp3' },
  { id: 'en_GB-cori-medium', name: 'Eva', gender: 'female' as const, sample: '/voice-samples/eva.mp3' },
]

export const DEFAULT_VOICE_ID = VOICE_CATALOG[0].id

function PlayingBars() {
  return (
    <span className="flex items-end gap-0.5 h-4 w-4" aria-hidden>
      <span className="w-1 h-2 bg-primary-500 rounded-full animate-pulse" style={{ animationDelay: '0ms' }} />
      <span className="w-1 h-4 bg-primary-500 rounded-full animate-pulse" style={{ animationDelay: '150ms' }} />
      <span className="w-1 h-3 bg-primary-500 rounded-full animate-pulse" style={{ animationDelay: '300ms' }} />
    </span>
  )
}

export default function VoicePicker({ value, onChange }: { value: string; onChange: (voiceId: string) => void }) {
  const [playingId, setPlayingId] = useState<string | null>(null)
  const audioRef = useRef<HTMLAudioElement | null>(null)

  useEffect(() => () => { audioRef.current?.pause() }, [])

  function toggleSample(id: string, src: string) {
    if (audioRef.current) {
      audioRef.current.pause()
      audioRef.current = null
    }
    if (playingId === id) {
      setPlayingId(null)
      return
    }
    const audio = new Audio(src)
    audioRef.current = audio
    audio.onended = () => setPlayingId(null)
    audio.onerror = () => setPlayingId(null)
    audio.play().catch(() => setPlayingId(null))
    setPlayingId(id)
  }

  return (
    <div className="grid grid-cols-2 gap-3">
      {VOICE_CATALOG.map((v) => {
        const selected = value === v.id
        const playing = playingId === v.id
        return (
          <div
            key={v.id}
            role="button"
            tabIndex={0}
            onClick={() => onChange(v.id)}
            onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onChange(v.id) } }}
            className={`relative flex items-center gap-2.5 p-3 rounded-xl border-2 cursor-pointer transition-all ${
              selected ? 'border-primary-500 bg-primary-50' : 'border-slate-200 hover:border-slate-300 bg-white'
            }`}
          >
            <div className={`w-9 h-9 rounded-full flex items-center justify-center text-sm font-bold flex-shrink-0 ${
              v.gender === 'male' ? 'bg-blue-100 text-blue-600' : 'bg-pink-100 text-pink-600'
            }`}>
              {v.name[0]}
            </div>
            <div className="flex-1 min-w-0">
              <div className="font-semibold text-sm text-slate-800">{v.name}</div>
              <div className="text-xs text-slate-400 capitalize">{v.gender}</div>
            </div>
            <button
              type="button"
              onClick={(e) => { e.stopPropagation(); toggleSample(v.id, v.sample) }}
              title={playing ? 'Stop sample' : 'Play sample'}
              className="p-2 rounded-full text-slate-400 hover:text-primary-600 hover:bg-primary-100 transition-colors flex-shrink-0"
            >
              {playing ? (
                <PlayingBars />
              ) : (
                <svg className="w-4 h-4" fill="currentColor" viewBox="0 0 24 24"><path d="M8 5v14l11-7z" /></svg>
              )}
            </button>
            {selected && (
              <span className="absolute -top-1.5 -right-1.5 w-4.5 h-4.5 w-[18px] h-[18px] rounded-full bg-primary-500 flex items-center justify-center shadow-sm">
                <svg className="w-2.5 h-2.5 text-white" fill="none" stroke="currentColor" strokeWidth={3} viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
                </svg>
              </span>
            )}
          </div>
        )
      })}
    </div>
  )
}
