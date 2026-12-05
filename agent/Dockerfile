# Agent service. Build from the repository root: docker build -f agent/Dockerfile .
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY shared/python/requirements.txt shared-requirements.txt
COPY agent/requirements.txt agent-requirements.txt
RUN pip install -r shared-requirements.txt -r agent-requirements.txt
COPY shared/python /src/shared
COPY agent /src/agent
RUN pip install --no-deps /src/shared /src/agent && rm -rf /src
RUN useradd --create-home secforce
USER secforce
EXPOSE 8000
CMD ["uvicorn", "secforce_agent.service:app", "--host", "0.0.0.0", "--port", "8000"]
