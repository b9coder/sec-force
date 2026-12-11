# Admin API (and the one-shot database bootstrap). Build from the repository root: docker build -f admin/api/Dockerfile .
ARG PYTHON_IMAGE=python:3.13-slim
FROM ${PYTHON_IMAGE}
# Package index: the public PyPI unless docker-compose passes an enterprise mirror (see .env.example, "Package repositories").
ARG PYPI_INDEX_URL=""
ARG PYPI_EXTRA_INDEX_URL=""
ARG PYPI_TRUSTED_HOST=""
# Local wheels (docker/wheels/*.whl) take precedence over the index; PYPI_NO_INDEX=true installs from them only.
ARG PYPI_NO_INDEX=""
COPY docker/wheels /wheels
RUN echo "[global]" > /etc/pip.conf \
 && echo "find-links = /wheels" >> /etc/pip.conf \
 && if [ "$PYPI_NO_INDEX" = "true" ]; then echo "no-index = true" >> /etc/pip.conf; fi \
 && if [ -n "$PYPI_INDEX_URL" ]; then echo "index-url = $PYPI_INDEX_URL" >> /etc/pip.conf; fi \
 && if [ -n "$PYPI_EXTRA_INDEX_URL" ]; then echo "extra-index-url = $PYPI_EXTRA_INDEX_URL" >> /etc/pip.conf; fi \
 && if [ -n "$PYPI_TRUSTED_HOST" ]; then echo "trusted-host = $PYPI_TRUSTED_HOST" >> /etc/pip.conf; fi
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY shared/python/requirements.txt shared-requirements.txt
COPY admin/api/requirements.txt admin-requirements.txt
RUN --mount=type=secret,id=netrc,target=/root/.netrc pip install -r shared-requirements.txt -r admin-requirements.txt $(ls /wheels/*.whl 2>/dev/null)
COPY shared/python /src/shared
COPY admin/api /src/admin
RUN --mount=type=secret,id=netrc,target=/root/.netrc pip install --no-deps /src/shared /src/admin \
 && mkdir -p /app/db && cp -r /src/shared/alembic.ini /src/shared/migrations /app/db/ \
 && cp /src/admin/scripts/bootstrap.sh /app/bootstrap.sh && chmod +x /app/bootstrap.sh && rm -rf /src
RUN useradd --create-home secforce && chown -R secforce /app
USER secforce
EXPOSE 8000
CMD ["uvicorn", "admin_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
