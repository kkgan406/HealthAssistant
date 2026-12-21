FROM python:3.12-slim AS api
WORKDIR /app
COPY pyproject.toml alembic.ini ./
COPY healthassist ./healthassist
RUN pip install --no-cache-dir .
COPY migrations ./migrations
COPY deploy/grant_roles.py ./deploy/grant_roles.py
COPY examples/knowledge-demo.json ./examples/knowledge-demo.json
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
CMD ["python", "-m", "uvicorn", "healthassist.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers"]

FROM node:24-alpine AS web-build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit
COPY tsconfig.web.json vite.config.ts ./
COPY frontend ./frontend
RUN npm run build

FROM nginx:1.28-alpine AS web
COPY --from=web-build /app/frontend/dist /usr/share/nginx/html
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf
