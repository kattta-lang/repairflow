# RepairFlow · образ сервісу.
# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
#
# Три стадії: base — залежності й код; test — base + pytest і тести;
# runtime — образ, що запускається (остання стадія, тож саме її збирає
# docker compose за замовчуванням). Тести в робочий образ не потрапляють.

FROM python:3.12-slim AS base

# Не писати .pyc і не буферизувати stdout — інакше логи губляться при падінні.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Залежності окремим шаром: кеш не інвалідовується при зміні коду.
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore -r requirements.txt

COPY app/ ./app/
COPY migrations/ ./migrations/


FROM base AS test

COPY requirements-dev.txt pytest.ini ./
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore -r requirements-dev.txt
COPY tests/ ./tests/
CMD ["pytest", "-q", "-p", "no:cacheprovider"]


FROM base AS runtime

# Secure-by-Design: процес не працює від root.
RUN useradd --create-home --uid 10001 appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status==200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
