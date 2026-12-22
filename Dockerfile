FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 --create-home app && mkdir /app/data && chown app /app/data
COPY platform_app platform_app
COPY scripts scripts
USER 10001
ENV DB_PATH=/app/data/platform.db PYTHONDONTWRITEBYTECODE=1
EXPOSE 8000
CMD ["uvicorn","platform_app.main:app","--host","0.0.0.0","--port","8000"]
