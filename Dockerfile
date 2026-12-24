FROM python:3.12-slim
WORKDIR /srv/bot
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
CMD ["python", "main.py"]
