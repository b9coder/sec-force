# Chat API. Build from the repository root: docker build -f chat/api/Dockerfile .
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
COPY chat/api/requirements.txt chat-requirements.txt
RUN --mount=type=secret,id=netrc,target=/root/.netrc pip install -r shared-requirements.txt -r chat-requirements.txt $(ls /wheels/*.whl 2>/dev/null)
COPY shared/python /src/shared
COPY chat/api /src/chat
RUN --mount=type=secret,id=netrc,target=/root/.netrc pip install --no-deps /src/shared /src/chat && rm -rf /src
RUN useradd --create-home secforce && mkdir -p /data/email_outbox && chown -R secforce /data
USER secforce
ENV EMAIL_OUTBOX_DIR=/data/email_outbox
EXPOSE 8000
CMD ["uvicorn", "chat_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
