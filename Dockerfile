FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY services ./services
COPY mocks ./mocks

ARG APP_MODULE=services.gateway
ENV APP_MODULE=${APP_MODULE} DATA_DIR=/data
EXPOSE 8000
CMD ["sh", "-c", "exec python -m uvicorn \"${APP_MODULE}:app\" --host 0.0.0.0 --port 8000"]
