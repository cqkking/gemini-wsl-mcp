FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py .

ENV WORKSPACE_ROOT=/app
ENV UNRESTRICTED_MODE=false

# Default to stdio transport for MCP registry/Glama introspection;
# override CMD to `["python", "server.py"]` with OAuth env vars for Streamable HTTP mode.
CMD ["python", "server.py", "--stdio"]
