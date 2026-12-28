FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install uv for fast, lockfile-based dependency installs.
RUN pip install --no-cache-dir uv

# Copy dependency metadata + source, then install the package.
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY main.py ./
RUN uv pip install --system --no-cache .

# Seed local state so the container can compute the scraper delta.
COPY articles ./articles
COPY manifest.json ./

# Runs once and exits 0: docker run -e API_KEY=... main.py
CMD ["python", "main.py"]
