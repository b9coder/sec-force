# admin web app. Build from the repository root: docker build -f admin/web/Dockerfile .
ARG NODE_IMAGE=node:22-alpine
ARG NGINX_IMAGE=nginx:1.27-alpine
FROM ${NODE_IMAGE} AS build
# npm registry: the public one unless docker-compose passes an enterprise mirror (see .env.example, "Package repositories").
ARG NPM_REGISTRY=""
WORKDIR /repo
COPY package.json package-lock.json ./
COPY shared/web/package.json shared/web/
COPY chat/web/package.json chat/web/
COPY admin/web/package.json admin/web/
RUN --mount=type=secret,id=npmrc,target=/root/.npmrc \
    NPM_CONFIG_REGISTRY="${NPM_REGISTRY:-https://registry.npmjs.org/}" npm ci
COPY shared/web shared/web
COPY admin/web admin/web
ARG VITE_CHAT_URL
ARG VITE_ADMIN_URL
RUN npm run build --workspace @secforce/admin-web

FROM ${NGINX_IMAGE}
COPY admin/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /repo/admin/web/dist /usr/share/nginx/html
EXPOSE 80
