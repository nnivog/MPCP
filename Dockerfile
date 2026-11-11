FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

# Data lives on a persistent volume, never in the image.
ENV MPCP_DATA_DIR=/data MPCP_HOST=0.0.0.0 MPCP_PORT=7860
RUN mkdir -p /data
EXPOSE 7860
CMD ["python", "app.py"]
