FROM python:3.13-slim

# onnxruntime va OpenCV uchun tizim kutubxonalari
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Faqat bot kodi ko‘chiriladi: .env, kalit va ma’lumotlar obrazga tushmaydi.
COPY bot ./bot

CMD ["python", "-m", "bot"]
