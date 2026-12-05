# Admin API (and the one-shot database bootstrap). Build from the repository root: docker build -f admin/api/Dockerfile .
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY shared/python/requirements.txt shared-requirements.txt
COPY admin/api/requirements.txt admin-requirements.txt
RUN pip install -r shared-requirements.txt -r admin-requirements.txt
COPY shared/python /src/shared
COPY admin/api /src/admin
RUN pip install --no-deps /src/shared /src/admin \
 && mkdir -p /app/db && cp -r /src/shared/alembic.ini /src/shared/migrations /app/db/ \
 && cp /src/admin/scripts/bootstrap.sh /app/bootstrap.sh && chmod +x /app/bootstrap.sh && rm -rf /src
RUN useradd --create-home secforce && chown -R secforce /app
USER secforce
EXPOSE 8000
CMD ["uvicorn", "admin_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
