FROM python:3.12-slim

WORKDIR /app

# Install dependencies first (Docker caches this layer)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Listen on all interfaces so other containers can reach this one
ENV HOST=0.0.0.0
# Print logs immediately (needed for "bought book ..." to show up)
ENV PYTHONUNBUFFERED=1

EXPOSE 5002
CMD ["python", "app.py"]