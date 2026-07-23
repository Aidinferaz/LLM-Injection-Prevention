FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .
COPY datasets ./datasets
COPY configs ./configs
RUN mkdir -p /data/raw /data/processed

EXPOSE 8000
CMD ["uvicorn", "injection_prevention.api:app", "--host", "0.0.0.0", "--port", "8000"]

