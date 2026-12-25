FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    AEROPANO_HOST=0.0.0.0 \
    AEROPANO_PORT=8765 \
    AEROPANO_DATA=/data

RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY run.py cli.py ./
COPY app ./app

VOLUME ["/data"]
EXPOSE 8765

CMD ["python", "run.py", "--host", "0.0.0.0", "--port", "8765", "--no-browser"]
