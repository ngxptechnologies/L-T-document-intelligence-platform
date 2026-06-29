# Frontend — L&T Files Assistant

React + Vite + TypeScript + Tailwind CSS frontend.

## Pages

| Route                               | Page             |
|-------------------------------------|------------------|
| `/login`                            | Login            |
| `/projects`                         | Projects list    |
| `/projects/:id/documents`           | Documents upload |
| `/projects/:id/chat`                | Chat interface   |
| `/projects/:id/chat/:sessionId`     | Chat session     |

## Run

```bash
npm install
npm run dev      # dev server → http://localhost:5173
npm run build    # production build → dist/
```

## Structure

```
src/
├── api/
│   ├── client.ts      # Axios instance with JWT interceptor
│   ├── projects.ts    # Projects API
│   ├── documents.ts   # Documents API (upload, status, download)
│   └── chat.ts        # Chat sessions + SSE streaming
├── store/
│   └── auth.ts        # Zustand auth state (persisted)
├── components/
│   └── Layout.tsx     # Top nav + breadcrumbs wrapper
├── pages/
│   ├── LoginPage.tsx
│   ├── ProjectsPage.tsx
│   ├── DocumentsPage.tsx
│   └── ChatPage.tsx
├── App.tsx            # Routes + protected routes
└── main.tsx           # React entry
```

## Environment

Create `frontend/.env.local` to override the API URL:
```
VITE_API_URL=http://your-backend:8000/api/v1
```

By default the Vite dev server proxies `/api` → `http://localhost:8000`,
so no `.env.local` is needed for local development.
