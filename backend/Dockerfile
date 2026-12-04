FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
RUN useradd --create-home secforce && mkdir -p /data/email_outbox && chown -R secforce /app /data
USER secforce
ENV EMAIL_OUTBOX_DIR=/data/email_outbox
EXPOSE 8000
ENTRYPOINT ["/app/scripts/entrypoint.sh"]
