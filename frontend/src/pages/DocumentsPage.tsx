import { useRef, useState, useCallback, DragEvent, Fragment } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { documentsApi, Document } from '@/api/documents'
import { projectsApi } from '@/api/projects'
import { getErrorMessage } from '@/api/client'
import Layout from '@/components/Layout'
import VoicePicker, { DEFAULT_VOICE_ID } from '@/components/VoicePicker'

// Codes match common/constants.py TaskStatus (StrEnum) exactly:
// UNSTART="0", RUNNING="1", CANCEL="2", DONE="3", FAIL="4".
// A prior version of this map had DONE/FAIL swapped ('2'=Ready, '3'=Failed), which caused every
// successfully parsed document to display as "Failed"/"Partially parsed" — chunk_num was always
// correct because that updates through a separate path; only this status label was wrong.
const STATUS_CONFIG: Record<string, { label: string; color: string; dot: string }> = {
  '0':      { label: 'Queued',    color: 'text-amber-700 bg-amber-50 border-amber-200',   dot: 'bg-amber-400' },
  '1':      { label: 'Parsing',   color: 'text-blue-700 bg-blue-50 border-blue-200',      dot: 'bg-blue-500' },
  '2':      { label: 'Cancelled', color: 'text-slate-600 bg-slate-50 border-slate-200',   dot: 'bg-slate-400' },
  '3':      { label: 'Ready',     color: 'text-emerald-700 bg-emerald-50 border-emerald-200', dot: 'bg-emerald-500' },
  '4':      { label: 'Failed',    color: 'text-red-700 bg-red-50 border-red-200',         dot: 'bg-red-500' },
  unstart:  { label: 'Queued',    color: 'text-amber-700 bg-amber-50 border-amber-200',   dot: 'bg-amber-400' },
  running:  { label: 'Parsing',   color: 'text-blue-700 bg-blue-50 border-blue-200',      dot: 'bg-blue-500' },
  cancel:   { label: 'Cancelled', color: 'text-slate-600 bg-slate-50 border-slate-200',   dot: 'bg-slate-400' },
  done:     { label: 'Ready',     color: 'text-emerald-700 bg-emerald-50 border-emerald-200', dot: 'bg-emerald-500' },
  fail:     { label: 'Failed',    color: 'text-red-700 bg-red-50 border-red-200',         dot: 'bg-red-500' },
}

type FileKind = 'document' | 'spreadsheet' | 'presentation' | 'image' | 'drawing'

const EXT_KIND: Record<string, FileKind> = {
  pdf: 'document', docx: 'document', doc: 'document', txt: 'document', md: 'document',
  xlsx: 'spreadsheet', xls: 'spreadsheet', csv: 'spreadsheet',
  pptx: 'presentation', ppt: 'presentation',
  png: 'image', jpg: 'image', jpeg: 'image',
  // dwg: 'drawing', dxf: 'drawing',
}

const KIND_STYLE: Record<FileKind, string> = {
  document: 'text-blue-500 bg-blue-50',
  spreadsheet: 'text-emerald-600 bg-emerald-50',
  presentation: 'text-orange-500 bg-orange-50',
  image: 'text-purple-500 bg-purple-50',
  drawing: 'text-indigo-500 bg-indigo-50',
}

function FileTypeIcon({ ext }: { ext: string }) {
  const kind = EXT_KIND[ext] ?? 'document'
  const paths: Record<FileKind, JSX.Element> = {
    document: <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />,
    spreadsheet: <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M4 5a1 1 0 011-1h14a1 1 0 011 1v14a1 1 0 01-1 1H5a1 1 0 01-1-1V5zM4 10h16M4 15h16M10 4v16" />,
    presentation: <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M3 4h18M4 4v11a1 1 0 001 1h14a1 1 0 001-1V4M9 20l1.5-4h3L15 20" />,
    image: <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M4 5a1 1 0 011-1h14a1 1 0 011 1v14a1 1 0 01-1 1H5a1 1 0 01-1-1V5zM8 10a1 1 0 100-2 1 1 0 000 2zm-4 8l5-5a1 1 0 011.4 0L14 16l3-3a1 1 0 011.4 0l1.6 1.6" />,
    drawing: <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.75} d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3zM12 3v18M4 7.5l8 4.5 8-4.5" />,
  }
  return (
    <span className={`inline-flex items-center justify-center w-8 h-8 rounded-lg flex-shrink-0 ${KIND_STYLE[kind]}`}>
      <svg className="w-4.5 h-4.5 w-[18px] h-[18px]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
        {paths[kind]}
      </svg>
    </span>
  )
}

function isFailedStatus(status: string) {
  return ['4', 'fail', 'failed'].includes(status)
}

function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1048576).toFixed(1)} MB`
}

function StatusBadge({ status, progress, chunkCount }: { status: string; progress: number; chunkCount: number }) {
  const partial = isFailedStatus(status) && chunkCount > 0
  const cfg = partial
    ? { label: 'Partially parsed', color: 'text-amber-700 bg-amber-50 border-amber-200', dot: 'bg-amber-500' }
    : STATUS_CONFIG[status] ?? { label: status, color: 'text-slate-600 bg-slate-50 border-slate-200', dot: 'bg-slate-400' }
  const isActive = ['0', '1', 'pending', 'running'].includes(status)
  return (
    <div className="space-y-1.5">
      <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium border ${cfg.color}`}>
        <span className={`w-1.5 h-1.5 rounded-full ${cfg.dot} ${isActive ? 'animate-pulse' : ''}`} />
        {cfg.label}
      </span>
      {isActive && progress > 0 && (
        <div className="w-24">
          <div className="flex justify-between text-[10px] text-slate-400 mb-0.5">
            <span>{Math.round(progress * 100)}%</span>
          </div>
          <div className="h-1 bg-slate-100 rounded-full overflow-hidden">
            <div
              className="h-full bg-blue-500 rounded-full transition-all duration-500"
              style={{ width: `${Math.round(progress * 100)}%` }}
            />
          </div>
        </div>
      )}
    </div>
  )
}

export default function DocumentsPage() {
  const { projectId } = useParams<{ projectId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const fileRef = useRef<HTMLInputElement>(null)
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState('')
  const [dragOver, setDragOver] = useState(false)
  const [expandedError, setExpandedError] = useState<string | null>(null)

  const { data: docs = [], isLoading } = useQuery({
    queryKey: ['documents', projectId],
    queryFn: () => documentsApi.list(projectId!),
    refetchInterval: (query) => {
      const data = query.state.data as Document[] | undefined
      const hasActive = data?.some((d) => ['0', '1', 'pending', 'running'].includes(d.status))
      return hasActive ? 3000 : false
    },
  })

  const { data: project } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => projectsApi.get(projectId!),
  })

  const voiceMutation = useMutation({
    mutationFn: (voice_id: string) => projectsApi.update(projectId!, { voice_id }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['project', projectId] }),
  })

  const deleteMutation = useMutation({
    mutationFn: ({ docId }: { docId: string }) => documentsApi.delete(projectId!, docId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['documents', projectId] }),
  })

  const reparseMutation = useMutation({
    mutationFn: ({ docId }: { docId: string }) => documentsApi.reparse(projectId!, docId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['documents', projectId] }),
  })

  async function uploadFiles(files: File[]) {
    if (!files.length) return
    setUploadError('')
    setUploading(true)
    try {
      for (const file of files) await documentsApi.upload(projectId!, file)
      qc.invalidateQueries({ queryKey: ['documents', projectId] })
    } catch (err: unknown) {
      setUploadError(getErrorMessage(err, 'Upload failed. Please try again.'))
    } finally {
      setUploading(false)
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  const handleDrop = useCallback((e: DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setDragOver(false)
    const files = Array.from(e.dataTransfer.files)
    if (files.length) uploadFiles(files)
  }, [projectId])

  const readyCount = (docs as Document[]).filter(d => ['3', 'done'].includes(d.status)).length
  const parsingCount = (docs as Document[]).filter(d => ['0', '1', 'pending', 'running'].includes(d.status)).length
  const failedCount = (docs as Document[]).filter(d => isFailedStatus(d.status)).length

  return (
    <Layout title="Documents">
      {/* Header */}
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Documents</h1>
          <p className="text-sm text-slate-500 mt-0.5">
            {docs.length > 0
              ? `${readyCount} ready · ${parsingCount} processing${failedCount > 0 ? ` · ${failedCount} failed (resumable)` : ''} · ${docs.length} total`
              : 'Upload files to build your knowledge base'}
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => navigate(`/projects/${projectId}/chat`)}
            className="flex items-center gap-2 px-4 py-2 border border-slate-200 text-slate-600 hover:bg-slate-50 rounded-xl text-sm font-medium transition-colors"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 10h.01M12 10h.01M16 10h.01M9 16H5a2 2 0 01-2-2V6a2 2 0 012-2h14a2 2 0 012 2v8a2 2 0 01-2 2h-5l-3 3v-3z" />
            </svg>
            Open Chat
          </button>
          <button
            onClick={() => fileRef.current?.click()}
            disabled={uploading}
            className="flex items-center gap-2 px-4 py-2 bg-primary-600 hover:bg-primary-700 disabled:opacity-60 text-white rounded-xl text-sm font-medium transition-all shadow-sm hover:shadow-md"
          >
            {uploading ? (
              <>
                <svg className="w-4 h-4 animate-spin" fill="none" viewBox="0 0 24 24">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                </svg>
                Uploading…
              </>
            ) : (
              <>
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
                </svg>
                Upload Files
              </>
            )}
          </button>
          <input
            ref={fileRef}
            type="file"
            multiple
            accept=".pdf,.docx,.doc,.xlsx,.xls,.pptx,.ppt,.txt,.md,.csv,.png,.jpg,.jpeg,.dwg,.dxf"
            onChange={(e) => uploadFiles(Array.from(e.target.files ?? []))}
            className="hidden"
          />
        </div>
      </div>

      {uploadError && (
        <div className="flex items-center gap-2 bg-red-50 border border-red-200 text-red-700 rounded-xl px-4 py-3 mb-4 text-sm animate-fade-in">
          <svg className="w-4 h-4 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
          </svg>
          {uploadError}
          <button onClick={() => setUploadError('')} className="ml-auto text-red-400 hover:text-red-600 flex-shrink-0">
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
      )}

      {isLoading ? (
        <div className="space-y-2">
          {[1, 2, 3].map((i) => (
            <div key={i} className="bg-white rounded-xl border border-slate-200 h-16 animate-pulse" />
          ))}
        </div>
      ) : docs.length === 0 ? (
        /* Drop zone */
        <div
          onDrop={handleDrop}
          onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
          onDragLeave={() => setDragOver(false)}
          onClick={() => fileRef.current?.click()}
          className={`border-2 border-dashed rounded-2xl p-16 text-center cursor-pointer transition-all duration-200 ${
            dragOver
              ? 'border-primary-400 bg-primary-50 scale-[1.01]'
              : 'border-slate-200 bg-white hover:border-primary-300 hover:bg-primary-50/50'
          }`}
        >
          <div className={`w-16 h-16 rounded-2xl mx-auto flex items-center justify-center mb-4 transition-colors ${
            dragOver ? 'bg-primary-100' : 'bg-slate-100'
          }`}>
            <svg className={`w-8 h-8 ${dragOver ? 'text-primary-500' : 'text-slate-400'}`} fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
            </svg>
          </div>
          <p className="text-slate-700 font-semibold text-base">
            {dragOver ? 'Drop files here' : 'Drag & drop files or click to browse'}
          </p>
          <p className="text-slate-400 text-sm mt-1.5">PDF, DOCX, XLSX, images and more</p>
          <div className="flex flex-wrap justify-center gap-1.5 mt-4">
            {['PDF', 'DOCX', 'XLSX', 'PNG', 'TXT'].map((ext) => (
              <span key={ext} className="px-2 py-0.5 bg-slate-100 text-slate-500 text-xs rounded-md font-mono">{ext}</span>
            ))}
          </div>
        </div>
      ) : (
        <>
          {/* Drag-and-drop overlay when docs exist */}
          <div
            onDrop={handleDrop}
            onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
            onDragLeave={() => setDragOver(false)}
            className={`fixed inset-0 z-30 pointer-events-none transition-opacity duration-200 ${dragOver ? 'opacity-100 pointer-events-auto' : 'opacity-0'}`}
          >
            <div className={`absolute inset-4 rounded-2xl border-2 border-dashed transition-all duration-200 flex items-center justify-center ${
              dragOver ? 'border-primary-400 bg-primary-50/95' : 'border-transparent'
            }`}>
              <div className="text-center">
                <svg className="w-16 h-16 text-primary-400 mx-auto mb-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
                </svg>
                <p className="text-primary-700 font-bold text-xl">Drop to upload</p>
              </div>
            </div>
          </div>

          <div
            onDrop={handleDrop}
            onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
            onDragLeave={() => setDragOver(false)}
            className="bg-white rounded-2xl border border-slate-200 shadow-card overflow-hidden animate-fade-in"
          >
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-100 bg-slate-50/80">
                  <th className="px-5 py-3.5 text-left text-xs font-semibold text-slate-500 uppercase tracking-wide">File</th>
                  <th className="px-5 py-3.5 text-left text-xs font-semibold text-slate-500 uppercase tracking-wide">Size</th>
                  <th className="px-5 py-3.5 text-left text-xs font-semibold text-slate-500 uppercase tracking-wide">Status</th>
                  <th className="px-5 py-3.5 text-left text-xs font-semibold text-slate-500 uppercase tracking-wide">Chunks</th>
                  <th className="px-5 py-3.5 text-right text-xs font-semibold text-slate-500 uppercase tracking-wide">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-50">
                {(docs as Document[]).map((d) => {
                  const ext = d.name.split('.').pop()?.toLowerCase() ?? ''
                  const failed = isFailedStatus(d.status)
                  const isExpanded = expandedError === d.id
                  return (
                    <Fragment key={d.id}>
                      <tr className="hover:bg-slate-50/60 transition-colors group">
                        <td className="px-5 py-3.5">
                          <div className="flex items-center gap-3">
                            <FileTypeIcon ext={ext} />
                            <div>
                              <div className="text-slate-800 font-medium text-sm truncate max-w-xs">{d.name}</div>
                              {d.message && (
                                <button
                                  onClick={() => setExpandedError(isExpanded ? null : d.id)}
                                  className="text-xs text-red-500 mt-0.5 truncate max-w-xs text-left hover:underline block"
                                  title="Click to see full details"
                                >
                                  {d.message}
                                </button>
                              )}
                            </div>
                          </div>
                        </td>
                        <td className="px-5 py-3.5 text-slate-500 text-sm tabular-nums">{formatBytes(d.size)}</td>
                        <td className="px-5 py-3.5">
                          <StatusBadge status={d.status} progress={d.progress} chunkCount={d.chunk_count} />
                        </td>
                        <td className="px-5 py-3.5 text-slate-500 text-sm tabular-nums">{d.chunk_count || '—'}</td>
                        <td className="px-5 py-3.5">
                          <div className={`flex justify-end items-center gap-1 transition-opacity ${failed ? '' : 'opacity-0 group-hover:opacity-100'}`}>
                            {failed ? (
                              <button
                                onClick={() => reparseMutation.mutate({ docId: d.id })}
                                disabled={reparseMutation.isPending && reparseMutation.variables?.docId === d.id}
                                title="Resume processing — only the failed section will be reprocessed, completed chunks are kept"
                                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold text-white bg-amber-500 hover:bg-amber-600 disabled:opacity-60 transition-colors"
                              >
                                {reparseMutation.isPending && reparseMutation.variables?.docId === d.id ? (
                                  <svg className="w-3.5 h-3.5 animate-spin" fill="none" viewBox="0 0 24 24">
                                    <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                                    <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                                  </svg>
                                ) : (
                                  <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                                  </svg>
                                )}
                                {reparseMutation.isPending && reparseMutation.variables?.docId === d.id ? 'Queuing…' : 'Resume'}
                              </button>
                            ) : (
                              <button
                                onClick={() => reparseMutation.mutate({ docId: d.id })}
                                disabled={reparseMutation.isPending && reparseMutation.variables?.docId === d.id}
                                title="Re-parse document"
                                className="p-1.5 rounded-lg text-slate-400 hover:text-primary-600 hover:bg-primary-50 transition-colors disabled:opacity-50"
                              >
                                {reparseMutation.isPending && reparseMutation.variables?.docId === d.id ? (
                                  <svg className="w-4 h-4 animate-spin" fill="none" viewBox="0 0 24 24">
                                    <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                                    <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                                  </svg>
                                ) : (
                                  <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                                  </svg>
                                )}
                              </button>
                            )}
                            <button
                              onClick={() => documentsApi.download(projectId!, d.id, d.name).catch((err) => setUploadError(getErrorMessage(err, 'Download failed')))}
                              title="Download"
                              className="p-1.5 rounded-lg text-slate-400 hover:text-primary-600 hover:bg-primary-50 transition-colors"
                            >
                              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
                              </svg>
                            </button>
                            <button
                              onClick={() => deleteMutation.mutate({ docId: d.id })}
                              title="Delete document"
                              className="p-1.5 rounded-lg text-slate-400 hover:text-red-500 hover:bg-red-50 transition-colors"
                            >
                              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                              </svg>
                            </button>
                          </div>
                        </td>
                      </tr>
                      {isExpanded && d.message && (
                        <tr className="bg-red-50/50 animate-fade-in">
                          <td colSpan={5} className="px-5 py-3 border-t border-red-100">
                            <div className="flex items-start gap-2">
                              <svg className="w-4 h-4 text-red-400 mt-0.5 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                              </svg>
                              <div>
                                <p className="text-xs text-red-700 font-mono whitespace-pre-wrap break-words">{d.message}</p>
                                {failed && (
                                  <p className="text-xs text-slate-500 mt-2">
                                    Click <span className="font-semibold text-amber-600">Resume</span> to continue — completed sections are kept, only the failed part is reprocessed.
                                  </p>
                                )}
                              </div>
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
            <div className="px-5 py-3 border-t border-slate-100 bg-slate-50/50 flex items-center justify-between">
              <p className="text-xs text-slate-400">
                {docs.length} file{docs.length !== 1 ? 's' : ''} · drag files anywhere to upload more
              </p>
              <button
                onClick={() => fileRef.current?.click()}
                className="text-xs text-primary-600 hover:text-primary-700 font-medium transition-colors"
              >
                + Add files
              </button>
            </div>
          </div>
        </>
      )}

      {/* Voice-chat voice — per-project selection, changeable any time */}
      <div className="mt-6 bg-white rounded-2xl border border-slate-200 shadow-card p-5 animate-fade-in">
        <h3 className="text-sm font-semibold text-slate-800">Voice-chat voice</h3>
        <p className="text-xs text-slate-400 mt-0.5 mb-4">
          Choose the voice used when this project speaks its chat replies aloud. Tap ▶ to preview.
        </p>
        <VoicePicker
          value={project?.voice_id || DEFAULT_VOICE_ID}
          onChange={(voice_id) => voiceMutation.mutate(voice_id)}
        />
        {voiceMutation.isPending && (
          <p className="text-xs text-primary-600 mt-3">Saving…</p>
        )}
      </div>
    </Layout>
  )
}
