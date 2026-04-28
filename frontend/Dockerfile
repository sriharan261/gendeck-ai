# frontend/Dockerfile — multi-stage build (§14.4)

# --- Stage 1: builder ---
FROM node:20-alpine AS builder

WORKDIR /app

# Install pnpm via corepack (bundled with Node 20)
RUN corepack enable && corepack prepare pnpm@9 --activate

COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY . .
# VITE_API_BASE_URL is baked into the bundle at build time; supplied as build arg
ARG VITE_API_BASE_URL
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN pnpm build

# --- Stage 2: runtime ---
FROM nginx:alpine AS runtime

# Non-root nginx (official image supports this as of 1.25)
RUN addgroup -g 1000 app && adduser -u 1000 -G app -D app

# Custom minimal nginx config
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=builder --chown=app:app /app/dist /usr/share/nginx/html

# nginx needs these writable when running non-root
RUN touch /var/run/nginx.pid \
    && chown -R app:app /var/run/nginx.pid /var/cache/nginx /var/log/nginx /usr/share/nginx/html

USER app

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD wget --quiet --tries=1 --spider http://localhost:8080/ || exit 1

EXPOSE 8080
CMD ["nginx", "-g", "daemon off;"]
