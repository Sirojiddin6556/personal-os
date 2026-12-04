FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 DB_PATH=/app/state/bot.db API_HOST=0.0.0.0
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd -r -u 10001 bot && mkdir -p /app/state && chown bot /app/state
USER bot
# база прогресса; учебные материалы (data/) остаются в образе
VOLUME ["/app/state"]
CMD ["python", "-m", "bot"]
