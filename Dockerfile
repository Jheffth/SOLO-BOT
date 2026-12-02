FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend ./backend
COPY frontend ./frontend
# só os manifestos: o Solo Camarim lê deles as ações do Estúdio (backend/nucleo/acoes_render.py)
COPY tools/solo_render/workflows ./tools/solo_render/workflows
WORKDIR /app/backend
RUN mkdir -p /app/dados/bella-audios /app/dados/biblioteca /app/dados/galeria /app/dados/render &&useradd -m solo && chown -R solo /app
USER solo
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
