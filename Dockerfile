# Use a lightweight python image
FROM python:3.11-slim

# Install system dependencies if any are needed
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR /app

# Copy dependency files
COPY pyproject.toml README.md ./
# Install uv tool to manage dependencies fast
RUN pip install --no-cache-dir uv

# Copy project source code
COPY . .

# Install environment dependencies via uv
RUN uv pip install --system -e . || uv pip install --system -r requirements.txt || pip install .

# Make sure main.py runs and exits
CMD ["python", "src/optisign/main.py"]
