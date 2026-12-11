# Data service (MCP + internal REST). Build from the repository root: docker build -f mcp-server/Dockerfile .
ARG PYTHON_IMAGE=python:3.13-slim
FROM ${PYTHON_IMAGE}
# Package index: the public PyPI unless docker-compose passes an enterprise mirror (see .env.example, "Package repositories").
ARG PYPI_INDEX_URL=""
ARG PYPI_EXTRA_INDEX_URL=""
ARG PYPI_TRUSTED_HOST=""
RUN echo "[global]" > /etc/pip.conf \
 && if [ -n "$PYPI_INDEX_URL" ]; then echo "index-url = $PYPI_INDEX_URL" >> /etc/pip.conf; fi \
 && if [ -n "$PYPI_EXTRA_INDEX_URL" ]; then echo "extra-index-url = $PYPI_EXTRA_INDEX_URL" >> /etc/pip.conf; fi \
 && if [ -n "$PYPI_TRUSTED_HOST" ]; then echo "trusted-host = $PYPI_TRUSTED_HOST" >> /etc/pip.conf; fi
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY shared/python/requirements.txt shared-requirements.txt
COPY mcp-server/requirements.txt mcp-requirements.txt
RUN --mount=type=secret,id=netrc,target=/root/.netrc pip install -r shared-requirements.txt -r mcp-requirements.txt
COPY shared/python /src/shared
COPY mcp-server /src/mcp-server
RUN --mount=type=secret,id=netrc,target=/root/.netrc pip install --no-deps /src/shared /src/mcp-server && rm -rf /src
RUN useradd --create-home secforce
USER secforce
EXPOSE 8000
CMD ["secforce-mcp"]
