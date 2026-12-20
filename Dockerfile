FROM node:24-alpine AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000 OPENBLAS_NUM_THREADS=1
WORKDIR /srv/backend
ARG REQUIREMENTS=requirements-web.txt
COPY backend/${REQUIREMENTS} ./requirements.txt
RUN python -m pip install --no-cache-dir --no-compile --no-deps -r requirements.txt \
    && python -m pip check \
    && useradd --create-home --uid 10001 expresser
COPY backend/alembic.ini ./
COPY backend/alembic/ ./alembic/
COPY backend/app/ ./app/
COPY --from=ui /ui/dist /srv/frontend/dist
USER expresser
EXPOSE 8000
CMD ["sh", "-ec", "python -m app.production check && python -m alembic upgrade head && python -m app.bootstrap && exec python -m uvicorn app.production:app --host 0.0.0.0 --port \"$PORT\" --no-proxy-headers --no-access-log"]
