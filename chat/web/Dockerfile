# chat web app. Build from the repository root: docker build -f chat/web/Dockerfile .
FROM node:22-alpine AS build
WORKDIR /repo
COPY package.json package-lock.json ./
COPY shared/web/package.json shared/web/
COPY chat/web/package.json chat/web/
COPY admin/web/package.json admin/web/
RUN npm ci
COPY shared/web shared/web
COPY chat/web chat/web
ARG VITE_CHAT_URL
ARG VITE_ADMIN_URL
RUN npm run build --workspace @secforce/chat-web

FROM nginx:1.27-alpine
COPY chat/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /repo/chat/web/dist /usr/share/nginx/html
EXPOSE 80
