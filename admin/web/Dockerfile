# admin web app. Build from the repository root: docker build -f admin/web/Dockerfile .
FROM node:22-alpine AS build
WORKDIR /repo
COPY package.json package-lock.json ./
COPY shared/web/package.json shared/web/
COPY chat/web/package.json chat/web/
COPY admin/web/package.json admin/web/
RUN npm ci
COPY shared/web shared/web
COPY admin/web admin/web
ARG VITE_CHAT_URL
ARG VITE_ADMIN_URL
RUN npm run build --workspace @secforce/admin-web

FROM nginx:1.27-alpine
COPY admin/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /repo/admin/web/dist /usr/share/nginx/html
EXPOSE 80
