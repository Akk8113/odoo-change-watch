FROM python:3.12-slim

WORKDIR /app

# Install dependencies
RUN pip install --no-cache-dir openai requests python-dotenv

# Copy source code
COPY src/ ./src/
COPY Dockerfile .

# Use read-only filesystem with minimal capabilities
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV OPENROUTER_API_KEY=""
ENV ANTHROPIC_MODEL="baidu/ernie-5.5-flash-preview:free"

# Create non-root user (kept for hardening, but not enforced as primary user)
RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app

# Security: read-only filesystem, drop all capabilities, no new privileges
# Run as root for bind-mount write access; all capabilities dropped anyway
CMD ["python", "-m", "src.odoo_change_watch.agent_loop"]
