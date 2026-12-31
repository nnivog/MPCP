FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt requirements.lock ./
# --require-hashes: every wheel is the one that was reviewed, or the build stops
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY . .

# Data lives on a persistent volume, never in the image.
ENV MPCP_DATA_DIR=/data MPCP_HOST=0.0.0.0 MPCP_PORT=7860
RUN mkdir -p /data
EXPOSE 7860
CMD ["python", "app.py"]
