# FastAPI backend (api.py) + Streamlit page (demo_ui.py) in one container; see docker-compose.yml.
# data/, the model cache and .env come from the host at run time, so the image holds code only.
FROM python:3.11-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

EXPOSE 8501
CMD ["sh", "docker/start.sh"]
