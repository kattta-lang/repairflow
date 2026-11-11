proxy_http_version 1.1;
proxy_set_header Host              $host;
proxy_set_header X-Real-IP         $remote_addr;
proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto $scheme;

# Наскрізний correlation ID (див. map у nginx.conf): переданий клієнтом або
# згенерований шлюзом. Далі він їде через усі сервіси та всі повідомлення
# в брокері, а клієнт отримує його у відповіді — для пошуку в логах.
proxy_set_header X-Correlation-Id  $rf_correlation_id;
# Сервіс теж повертає цей заголовок (з тим самим значенням) — його копію
# прибираємо, щоб у відповіді був рівно один X-Correlation-Id.
proxy_hide_header X-Correlation-Id;
add_header       X-Correlation-Id  $rf_correlation_id always;

proxy_connect_timeout 3s;
proxy_send_timeout    15s;
proxy_read_timeout    15s;

# Сервіс не відповідає або не резолвиться — JSON 503 замість сторінки nginx.
proxy_intercept_errors off;
error_page 502 503 504 = @service_unavailable;
