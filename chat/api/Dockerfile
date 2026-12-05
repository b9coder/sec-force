# Chat API. Build from the repository root: docker build -f chat/api/Dockerfile .
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY shared/python/requirements.txt shared-requirements.txt
COPY chat/api/requirements.txt chat-requirements.txt
RUN pip install -r shared-requirements.txt -r chat-requirements.txt
COPY shared/python /src/shared
COPY chat/api /src/chat
RUN pip install --no-deps /src/shared /src/chat && rm -rf /src
RUN useradd --create-home secforce && mkdir -p /data/email_outbox && chown -R secforce /data
USER secforce
ENV EMAIL_OUTBOX_DIR=/data/email_outbox
EXPOSE 8000
CMD ["uvicorn", "chat_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
