import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { projectsApi, Project } from '@/api/projects'
import Layout from '@/components/Layout'
import VoicePicker, { DEFAULT_VOICE_ID } from '@/components/VoicePicker'

function StatPill({ label, value }: { label: string; value: number }) {
  return (
    <div className="bg-white rounded-xl border border-slate-200 px-5 py-3.5 shadow-card">
      <div className="text-2xl font-bold text-slate-900 tabular-nums">{value}</div>
      <div className="text-xs text-slate-500 mt-0.5 font-medium">{label}</div>
    </div>
  )
}

function ProjectCard({ p, onChat, onDocs, onDelete, onRename, onDescriptionChange }: {
  p: Project
  onChat: () => void
  onDocs: () => void
  onDelete: () => void
  onRename: (name: string) => void
  onDescriptionChange: (description: string) => void
}) {
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const [renameValue, setRenameValue] = useState(p.name)
  const [editingDesc, setEditingDesc] = useState(false)
  const [descValue, setDescValue] = useState(p.description || '')

  const initials = p.name
    .split(/\s+/)
    .map((w: string) => w[0]?.toUpperCase())
    .slice(0, 2)
    .join('')

  function commitRename() {
    const trimmed = renameValue.trim()
    if (trimmed && trimmed !== p.name) onRename(trimmed)
    setRenaming(false)
  }

  function commitDescription() {
    const trimmed = descValue.trim()
    if (trimmed !== (p.description || '')) onDescriptionChange(trimmed)
    setEditingDesc(false)
  }

  return (
    <div className="bg-white rounded-2xl border border-slate-200 shadow-card hover:shadow-card-hover transition-all duration-200 flex flex-col group">
      {/* Card header accent */}
      <div className="h-1.5 bg-gradient-to-r from-primary-500 to-primary-400 rounded-t-2xl" />

      <div className="p-5 flex-1">
        <div className="flex items-start gap-3">
          {/* Avatar */}
          <div className="w-10 h-10 rounded-xl bg-primary-50 border border-primary-100 flex items-center justify-center text-primary-600 font-bold text-sm flex-shrink-0">
            {initials || '#'}
          </div>
          <div className="flex-1 min-w-0">
            {renaming ? (
              <input
                autoFocus
                value={renameValue}
                onChange={(e) => setRenameValue(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') commitRename()
                  else if (e.key === 'Escape') { setRenameValue(p.name); setRenaming(false) }
                }}
                onBlur={commitRename}
                className="w-full font-semibold text-slate-900 text-base border border-primary-300 rounded-lg px-2 py-1 outline-none focus:ring-2 focus:ring-primary-500"
              />
            ) : (
              <h3
                onClick={() => { setRenameValue(p.name); setRenaming(true) }}
                title="Click to rename"
                className="font-semibold text-slate-900 text-base truncate group-hover:text-primary-700 transition-colors cursor-text"
              >
                {p.name}
              </h3>
            )}
            {editingDesc ? (
              <textarea
                autoFocus
                rows={2}
                value={descValue}
                onChange={(e) => setDescValue(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); commitDescription() }
                  else if (e.key === 'Escape') { setDescValue(p.description || ''); setEditingDesc(false) }
                }}
                onBlur={commitDescription}
                placeholder="Add a description…"
                className="w-full text-slate-700 text-sm mt-0.5 border border-primary-300 rounded-lg px-2 py-1 outline-none focus:ring-2 focus:ring-primary-500 resize-none"
              />
            ) : p.description ? (
              <p
                onClick={() => { setDescValue(p.description || ''); setEditingDesc(true) }}
                title="Click to edit description"
                className="text-slate-500 text-sm mt-0.5 line-clamp-2 leading-relaxed cursor-text hover:text-slate-700 transition-colors"
              >
                {p.description}
              </p>
            ) : (
              <p
                onClick={() => { setDescValue(''); setEditingDesc(true) }}
                title="Click to add a description"
                className="text-slate-300 text-sm mt-0.5 italic cursor-text hover:text-slate-400 transition-colors"
              >
                No Description
              </p>
            )}
          </div>
        </div>

        {/* Stats */}
        <div className="flex gap-4 mt-4 pt-4 border-t border-slate-100">
          <div className="flex items-center gap-1.5 text-xs text-slate-500">
            <svg className="w-3.5 h-3.5 text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
            </svg>
            <span className="font-semibold text-slate-700">{Math.max(0, p.doc_count ?? 0)}</span> Documents
          </div>
          <div className="flex items-center gap-1.5 text-xs text-slate-500">
            <svg className="w-3.5 h-3.5 text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 10h16M4 14h16M4 18h16" />
            </svg>
            <span className="font-semibold text-slate-700">{Math.max(0, p.chunk_count ?? 0)}</span> Chunks
          </div>
        </div>
      </div>

      {/* Actions */}
      <div className="px-5 pb-4 flex gap-2">
        <button
          onClick={onDocs}
          className="flex-1 py-2 text-sm font-medium text-slate-600 bg-slate-50 hover:bg-slate-100 border border-slate-200 rounded-lg transition-colors"
        >
          Documents
        </button>
        <button
          onClick={onChat}
          className="flex-1 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-lg transition-colors shadow-sm"
        >
          Chat
        </button>
        {confirmDelete ? (
          <div className="flex gap-1">
            <button
              onClick={() => { onDelete(); setConfirmDelete(false) }}
              className="px-3 py-2 text-xs font-medium text-white bg-red-500 hover:bg-red-600 rounded-lg transition-colors"
            >
              Confirm
            </button>
            <button
              onClick={() => setConfirmDelete(false)}
              className="px-3 py-2 text-xs font-medium text-slate-500 hover:bg-slate-100 rounded-lg transition-colors"
            >
              Cancel
            </button>
          </div>
        ) : (
          <button
            onClick={() => setConfirmDelete(true)}
            title="Delete project"
            className="p-2 rounded-lg text-slate-300 hover:text-red-500 hover:bg-red-50 transition-colors"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
            </svg>
          </button>
        )}
      </div>
    </div>
  )
}

export default function ProjectsPage() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [voiceId, setVoiceId] = useState(DEFAULT_VOICE_ID)

  const { data: projects = [], isLoading } = useQuery({
    queryKey: ['projects'],
    queryFn: projectsApi.list,
  })

  const createMutation = useMutation({
    mutationFn: projectsApi.create,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['projects'] })
      setShowCreate(false)
      setName('')
      setDescription('')
      setVoiceId(DEFAULT_VOICE_ID)
    },
  })

  const deleteMutation = useMutation({
    mutationFn: projectsApi.delete,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['projects'] }),
  })

  const renameMutation = useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) => projectsApi.update(id, { name }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['projects'] }),
  })

  const descriptionMutation = useMutation({
    mutationFn: ({ id, description }: { id: string; description: string }) => projectsApi.update(id, { description }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['projects'] }),
  })

  const totalDocs = (projects as Project[]).reduce((s, p) => s + Math.max(0, p.doc_count ?? 0), 0)
  const totalChunks = (projects as Project[]).reduce((s, p) => s + Math.max(0, p.chunk_count ?? 0), 0)

  return (
    <Layout>
      {/* Page header */}
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Projects</h1>
          <p className="text-sm text-slate-500 mt-0.5">Manage knowledge bases for your L&T projects</p>
        </div>
        <button
          onClick={() => setShowCreate(true)}
          className="bg-primary-600 hover:bg-primary-700 text-white px-4 py-2 rounded-xl text-sm font-medium transition-all shadow-sm hover:shadow-md flex items-center gap-2"
        >
          <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.5} d="M12 4v16m8-8H4" />
          </svg>
          New Project
        </button>
      </div>

      {/* Stats row */}
      {!isLoading && projects.length > 0 && (
        <div className="grid grid-cols-3 gap-4 mb-6">
          <StatPill label="Total Projects" value={projects.length} />
          <StatPill label="Total Documents" value={totalDocs} />
          <StatPill label="Total Chunks" value={totalChunks} />
        </div>
      )}

      {/* Content */}
      {isLoading ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {[1, 2, 3].map((i) => (
            <div key={i} className="bg-white rounded-2xl border border-slate-200 h-52 animate-pulse">
              <div className="h-1.5 bg-slate-200 rounded-t-2xl" />
              <div className="p-5 space-y-3">
                <div className="flex gap-3">
                  <div className="w-10 h-10 bg-slate-100 rounded-xl" />
                  <div className="flex-1 space-y-2">
                    <div className="h-4 bg-slate-100 rounded w-3/4" />
                    <div className="h-3 bg-slate-100 rounded w-1/2" />
                  </div>
                </div>
              </div>
            </div>
          ))}
        </div>
      ) : projects.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-24 animate-fade-in">
          <div className="w-20 h-20 bg-slate-100 rounded-2xl flex items-center justify-center mb-5">
            <svg className="w-10 h-10 text-slate-300" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M3 7v10a2 2 0 002 2h14a2 2 0 002-2V9a2 2 0 00-2-2h-6l-2-2H5a2 2 0 00-2 2z" />
            </svg>
          </div>
          <h3 className="text-slate-700 font-semibold text-lg">No projects yet</h3>
          <p className="text-slate-400 text-sm mt-1">Create your first project to start uploading documents</p>
          <button
            onClick={() => setShowCreate(true)}
            className="mt-5 bg-primary-600 hover:bg-primary-700 text-white px-5 py-2 rounded-xl text-sm font-medium transition-colors"
          >
            Create first project
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4 animate-fade-in">
          {(projects as Project[]).map((p) => (
            <ProjectCard
              key={p.id}
              p={p}
              onChat={() => navigate(`/projects/${p.id}/chat`)}
              onDocs={() => navigate(`/projects/${p.id}/documents`)}
              onDelete={() => deleteMutation.mutate(p.id)}
              onRename={(name) => renameMutation.mutate({ id: p.id, name })}
              onDescriptionChange={(description) => descriptionMutation.mutate({ id: p.id, description })}
            />
          ))}
        </div>
      )}

      {/* Create modal */}
      {showCreate && (
        <div className="fixed inset-0 bg-black/50 backdrop-blur-sm flex items-center justify-center z-50 p-4 animate-fade-in">
          <div className="bg-white rounded-2xl shadow-modal w-full max-w-md animate-slide-up">
            <div className="flex items-center justify-between p-6 border-b border-slate-100">
              <h2 className="text-lg font-semibold text-slate-900">New Project</h2>
              <button
                onClick={() => setShowCreate(false)}
                className="text-slate-400 hover:text-slate-600 transition-colors p-1 rounded-lg hover:bg-slate-100"
              >
                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>
            <div className="p-6 space-y-4">
              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1.5">
                  Project Name <span className="text-red-400">*</span>
                </label>
                <input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && name.trim() && createMutation.mutate({ name: name.trim(), description, voice_id: voiceId })}
                  className="w-full border border-slate-300 rounded-xl px-3.5 py-2.5 text-sm text-slate-900 focus:ring-2 focus:ring-primary-500 focus:border-transparent outline-none"
                  placeholder="e.g. Construction Documents Phase 2"
                  autoFocus
                />
              </div>
              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1.5">Description</label>
                <textarea
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  rows={3}
                  className="w-full border border-slate-300 rounded-xl px-3.5 py-2.5 text-sm text-slate-900 focus:ring-2 focus:ring-primary-500 focus:border-transparent outline-none resize-none"
                  placeholder="Optional Project Description"
                />
              </div>
              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1.5">Voice-chat voice</label>
                <VoicePicker value={voiceId} onChange={setVoiceId} />
              </div>
            </div>
            <div className="flex gap-3 px-6 pb-6">
              <button
                onClick={() => setShowCreate(false)}
                className="flex-1 border border-slate-200 text-slate-600 py-2.5 rounded-xl text-sm font-medium hover:bg-slate-50 transition-colors"
              >
                Cancel
              </button>
              <button
                disabled={!name.trim() || createMutation.isPending}
                onClick={() => createMutation.mutate({ name: name.trim(), description, voice_id: voiceId })}
                className="flex-1 bg-primary-600 text-white py-2.5 rounded-xl text-sm font-semibold hover:bg-primary-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors shadow-sm"
              >
                {createMutation.isPending ? (
                  <span className="flex items-center justify-center gap-2">
                    <svg className="w-4 h-4 animate-spin" fill="none" viewBox="0 0 24 24">
                      <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                      <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                    </svg>
                    Creating…
                  </span>
                ) : 'Create Project'}
              </button>
            </div>
          </div>
        </div>
      )}
    </Layout>
  )
}
