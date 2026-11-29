FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 B7_PRODUCTION=1 B7_PHONE_MEMORY_ONLY=1 B7_MEMORY_DIR=/data/memory
WORKDIR /srv/b7
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY app/ app/
CMD ["python", "-m", "app.serve"]
