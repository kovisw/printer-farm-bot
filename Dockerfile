FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py .
COPY src src
RUN useradd --uid 10002 --no-create-home bot && mkdir data && chown bot data
USER bot
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/app/data
CMD ["python", "bot.py"]
