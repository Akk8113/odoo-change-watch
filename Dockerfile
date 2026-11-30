FROM python:3.12-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

# Copy source code
COPY src/ ./src/
COPY tests/ ./tests/

# Create non-root user
RUN useradd -m -u 1000 appuser

# Use read-only filesystem
RUN mkdir -p /app/secrets /app/output && \
    chown -R appuser:appuser /app/secrets /app/output

USER appuser

# Set environment
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Default entry point
CMD ["python", "-m", "src.odoo_change_watch.agent_loop"]
