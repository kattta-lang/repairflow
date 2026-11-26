# RepairFlow · фронтенд і єдина точка входу назовні.
FROM nginx:1.27-alpine

ENV DNS_RESOLVER=127.0.0.11
ENV SERVICE_DNS_SUFFIX=""
COPY nginx.conf        /etc/nginx/templates/default.conf.template
COPY proxy-common.inc  /etc/nginx/conf.d/proxy-common.inc
# Статичні сторінки без збірки: Bootstrap і Alpine.js лежать у vendor/.
COPY *.html            /usr/share/nginx/html/
COPY css/              /usr/share/nginx/html/css/
COPY js/               /usr/share/nginx/html/js/
COPY vendor/           /usr/share/nginx/html/vendor/

EXPOSE 80

HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=5 \
    CMD wget -qO- http://127.0.0.1/ >/dev/null || exit 1
