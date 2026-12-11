FROM python:3.11-slim

WORKDIR /app

# dependensi
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# kode + data + manual
COPY . .

# port dari host (Render/Railway/Fly set PORT)
ENV PORT=8000
EXPOSE 8000

# server.py membaca port dari argumen
CMD ["sh", "-c", "python server.py ${PORT}"]