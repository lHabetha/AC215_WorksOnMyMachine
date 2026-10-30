# Build from the repo root: docker build -f src/frontend/Dockerfile .
# Stage "build" turns the app into dist/ (docs/ms2/frontend-contract.md 7); an image that serves the app itself can
# copy dist/ from it (docker build --target build). The last stage serves dist/ with nginx for `make up` and passes
# /api/ to the api service, so the browser makes same-origin requests only.
FROM node:22-bookworm-slim AS build
WORKDIR /repo/src/frontend
COPY src/frontend/package.json src/frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY docs/ms2/api/openapi.yaml /repo/docs/ms2/api/openapi.yaml
COPY src/frontend/ ./
ARG GIT_SHA=dev
ENV VITE_APP_VERSION=$GIT_SHA
RUN npm run build

FROM nginx:1.27-alpine
COPY src/frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /repo/src/frontend/dist/ /usr/share/nginx/html/
EXPOSE 3000
