# Data service (MCP + internal REST). Build from the repository root: docker build -f mcp-server/Dockerfile .
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY shared/python/requirements.txt shared-requirements.txt
COPY mcp-server/requirements.txt mcp-requirements.txt
RUN pip install -r shared-requirements.txt -r mcp-requirements.txt
COPY shared/python /src/shared
COPY mcp-server /src/mcp-server
RUN pip install --no-deps /src/shared /src/mcp-server && rm -rf /src
RUN useradd --create-home secforce
USER secforce
EXPOSE 8000
CMD ["secforce-mcp"]
