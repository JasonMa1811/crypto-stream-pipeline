FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
COPY requirements-reader.txt .
RUN pip install -r requirements-reader.txt
COPY src/ src/
ENV PYTHONPATH=/app/src
RUN useradd --create-home reader
USER reader
CMD ["python", "-m", "cryptostream"]
