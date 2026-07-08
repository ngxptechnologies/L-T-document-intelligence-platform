# ── Build stage ──────────────────────────────────────────────────────────────
FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
# `npm install` (not `npm ci`) so newly added deps in package.json (e.g. rehype-raw) resolve even
# when package-lock.json hasn't been regenerated. It reconciles the lock during the build.
RUN npm install
COPY . .
RUN npm run build

# ── Serve stage ──────────────────────────────────────────────────────────────
FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80

# Uses 127.0.0.1, not localhost — inside this container "localhost" resolves to the IPv6
# loopback first, and nginx only binds IPv4 80, so wget's IPv6 attempt was refused, marking the
# container "unhealthy" even though real traffic (through the port mapping) worked fine.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1:80/ >/dev/null 2>&1 || exit 1
