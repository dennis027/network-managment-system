# Render "web" service: the Angular SPA and Django's static files behind nginx, which proxies
# /api, /ws and /admin to the backend service over Render's private network.
# Build context is the repository root (see render.yaml).
ARG NODE_IMAGE=node:22.14-alpine

FROM ${NODE_IMAGE} AS spa
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund --fetch-retries=6
COPY frontend/ .
RUN NG_CLI_ANALYTICS=false npx ng build --configuration production

# Django admin / API-docs static files, collected at build time (there is no shared volume on Render).
FROM python:3.12-slim AS static
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ .
RUN DJANGO_DEBUG=true python manage.py collectstatic --noinput >/dev/null

FROM nginxinc/nginx-unprivileged:1.27-alpine
# The image's entrypoint renders /etc/nginx/templates/*.template into conf.d, substituting only
# variables that exist in the environment (PORT, BACKEND_HOSTPORT); nginx's own $vars are untouched.
COPY deploy/render/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=spa /src/dist/nms/browser /usr/share/nginx/html
COPY --from=static /app/staticfiles /srv/static
ENV PORT=8080
EXPOSE 8080
