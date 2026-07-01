import { ReactNode } from 'react'
import { Link, useNavigate, useLocation, useParams } from 'react-router-dom'
import { useAuthStore } from '@/store/auth'

interface Props {
  children: ReactNode
  title?: string
}

function Avatar({ name }: { name: string }) {
  const initials = name
    .split(/\s+/)
    .map((w) => w[0]?.toUpperCase())
    .slice(0, 2)
    .join('')
  return (
    <div className="w-8 h-8 rounded-full bg-primary-500 flex items-center justify-center text-white text-xs font-bold flex-shrink-0">
      {initials || 'U'}
    </div>
  )
}

function ChevronRight() {
  return (
    <svg className="w-3.5 h-3.5 text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.5} d="M9 5l7 7-7 7" />
    </svg>
  )
}

export default function Layout({ children, title }: Props) {
  const navigate = useNavigate()
  const location = useLocation()
  const { user, logout } = useAuthStore()

  function handleLogout() {
    logout()
    navigate('/login', { replace: true })
  }

  const isDocuments = location.pathname.includes('/documents')
  const isChat = location.pathname.includes('/chat')
  const showBreadcrumb = isDocuments || isChat

  return (
    <div className="min-h-screen flex flex-col bg-slate-50">
      {/* Top nav */}
      <header className="bg-navy-800 text-white shadow-lg border-b border-slate-700/50 sticky top-0 z-40">
        <div className="max-w-screen-xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between">
          {/* Brand */}
          <Link to="/projects" className="flex items-center gap-3 group flex-shrink-0">
            <div className="w-8 h-8 bg-primary-500 rounded-lg flex items-center justify-center shadow-sm group-hover:bg-primary-400 transition-colors">
              <svg className="w-4.5 h-4.5 text-white w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
              </svg>
            </div>
            <div className="leading-none">
              <div className="font-bold text-white text-sm tracking-tight">L&T Files</div>
              <div className="text-slate-400 text-[10px] tracking-wide">AI Assistant</div>
            </div>
          </Link>

          {/* Breadcrumb — center */}
          {showBreadcrumb && (
            <nav className="hidden sm:flex items-center gap-2 text-sm absolute left-1/2 -translate-x-1/2">
              <Link to="/projects" className="text-slate-400 hover:text-white transition-colors font-medium">
                Projects
              </Link>
              {isDocuments && (
                <>
                  <ChevronRight />
                  <span className="text-white font-medium">{title || 'Documents'}</span>
                </>
              )}
              {isChat && (
                <>
                  <ChevronRight />
                  <span className="text-white font-medium">Chat</span>
                </>
              )}
            </nav>
          )}

          {/* Right — user */}
          <div className="flex items-center gap-3">
            <div className="hidden sm:flex items-center gap-2.5">
              <Avatar name={user?.username ?? 'U'} />
              <div className="leading-none">
                <div className="text-sm font-medium text-white">{user?.username}</div>
                <div className="text-[10px] text-slate-400 capitalize">{user?.role ?? 'user'}</div>
              </div>
            </div>
            <div className="w-px h-6 bg-slate-700 hidden sm:block" />
            <button
              onClick={handleLogout}
              className="flex items-center gap-1.5 text-slate-400 hover:text-white text-sm transition-colors px-2 py-1 rounded-md hover:bg-slate-700"
            >
              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1" />
              </svg>
              <span className="hidden sm:inline">Sign out</span>
            </button>
          </div>
        </div>
      </header>

      {/* Main */}
      <main className="flex-1 max-w-screen-xl mx-auto w-full px-4 sm:px-6 py-6">
        {children}
      </main>
    </div>
  )
}
