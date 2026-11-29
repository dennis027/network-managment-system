# Builds the Angular SPA and serves it from the same unprivileged nginx that proxies /api and /ws.
ARG NODE_IMAGE=node:22.14-alpine
FROM ${NODE_IMAGE} AS build
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund --fetch-retries=6
COPY . .
RUN NG_CLI_ANALYTICS=false npx ng build --configuration production

FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY --from=build /src/dist/nms/browser /usr/share/nginx/html
EXPOSE 8080
