# Free hosting on Hugging Face Spaces (Docker, CPU basic). Also works with any Docker host.
# On a free Space the disk is not kept: each restart starts again from the demo data.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=7860 \
    SESSION_COOKIE_SECURE=1 \
    BEHIND_PROXY=1 \
    SESSION_COOKIE_SAMESITE=None

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn==23.0.0

COPY . .
# Hugging Face runs the container as user 1000, so the database folder must be writable.
RUN mkdir -p /app/instance && chmod -R 777 /app/instance

EXPOSE 7860
# Use a SECRET_KEY set in the Space's settings, or make a random one at start-up.
# Load the demo data, then serve with one worker (SQLite and the login lockout live in one process).
CMD ["sh", "-c", "export SECRET_KEY=\"${SECRET_KEY:-$(python -c 'import secrets; print(secrets.token_hex(32))')}\"; flask --app run seed && exec gunicorn --bind 0.0.0.0:${PORT} --workers 1 --threads 8 --timeout 60 wsgi:application"]
