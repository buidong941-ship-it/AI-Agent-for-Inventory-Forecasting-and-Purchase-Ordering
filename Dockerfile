FROM python:3.13.18-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
COPY src ./src
COPY dashboard ./dashboard
RUN groupadd --gid 10001 inventory && useradd --uid 10001 --gid inventory --create-home inventory \
    && mkdir -p /app/data && chown -R inventory:inventory /app/data
ENV PYTHONUNBUFFERED=1
USER inventory
