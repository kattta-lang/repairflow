# RepairFlow · наскрізні тести проти запущеного стеку.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /e2e
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore -r requirements.txt
COPY . .
CMD ["pytest", "-q", "-p", "no:cacheprovider"]
