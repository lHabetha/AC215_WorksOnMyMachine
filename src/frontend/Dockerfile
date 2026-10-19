# Build from the repo root: docker build -f src/frontend/Dockerfile .
FROM nginx:1.27-alpine
COPY src/frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY src/frontend/site/ /usr/share/nginx/html/
EXPOSE 3000
