FROM python:3.11-slim
WORKDIR /app
COPY apps/edge-forwarder/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY apps/edge-forwarder/forwarder.py .
USER nobody
CMD ["python", "forwarder.py"]
