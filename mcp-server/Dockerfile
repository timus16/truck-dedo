FROM python:3.11-slim

WORKDIR /app

COPY shared/ shared/
COPY mcp-server/ mcp-server/

RUN pip install --no-cache-dir ./shared && \
    pip install --no-cache-dir -r mcp-server/requirements.txt

WORKDIR /app/mcp-server

EXPOSE 8002

CMD ["uvicorn", "mcp_server.app:app", "--host", "0.0.0.0", "--port", "8002"]