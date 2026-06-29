import { ReactNode } from 'react'
import { Link, useNavigate, useLocation } from 'react-router-dom'
import { useAuthStore } from '@/store/auth'

interface Props {
  children: ReactNode
  title?: string
}

export default function Layout({ children, title }: Props) {
  const navigate = useNavigate()
  const location = useLocation()
  const { user, logout } = useAuthStore()

  function handleLogout() {
    logout()
    navigate('/login', { replace: true })
  }

  return (
    <div className="min-h-screen flex flex-col bg-gray-50">
      {/* Top nav */}
      <header className="bg-primary-800 text-white shadow-md">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between">
          <Link to="/projects" className="flex items-center gap-2 font-bold text-lg tracking-tight">
            <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
            </svg>
            L&T Files Assistant
          </Link>

          <div className="flex items-center gap-4">
            {title && <span className="text-primary-200 text-sm hidden sm:block">{title}</span>}
            <div className="flex items-center gap-2">
              <span className="text-primary-200 text-sm">{user?.username}</span>
              <button
                onClick={handleLogout}
                className="text-primary-200 hover:text-white text-sm transition-colors"
              >
                Sign out
              </button>
            </div>
          </div>
        </div>
      </header>

      {/* Breadcrumb */}
      {location.pathname !== '/projects' && (
        <div className="bg-white border-b border-gray-200">
          <div className="max-w-7xl mx-auto px-4 sm:px-6 py-2">
            <nav className="text-sm text-gray-500 flex items-center gap-2">
              <Link to="/projects" className="hover:text-primary-600 transition-colors">Projects</Link>
              {location.pathname.includes('/documents') && (
                <><span>/</span><span className="text-gray-800">Documents</span></>
              )}
              {location.pathname.includes('/chat') && (
                <><span>/</span><span className="text-gray-800">Chat</span></>
              )}
            </nav>
          </div>
        </div>
      )}

      {/* Main */}
      <main className="flex-1 max-w-7xl mx-auto w-full px-4 sm:px-6 py-6">
        {children}
      </main>
    </div>
  )
}
