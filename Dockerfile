FROM quay.io/openshift/origin-cli:4.18 AS openshift-cli

FROM python:3.12-slim

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=openshift-cli /usr/bin/oc /usr/local/bin/oc

ENV LLAMA_STACK_BASE_URL=http://localhost:8321/v1 \
    LLAMA_STACK_API_KEY=fake \
    LLAMA_STACK_TIMEOUT_SECONDS=300 \
    PORT=8001 \
    UVICORN_RELOAD=false

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=3)" || exit 1

CMD ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8001"]
