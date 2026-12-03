# nginx for archive.tg.no: the landing page, the static years, and the way into
# pywb. Its config is made from years.tsv.
FROM python:3.14-alpine AS gen
COPY years.tsv /src/
COPY web/ /src/web/
RUN python3 /src/web/gen.py /src/years.tsv /src/web /out

FROM nginxinc/nginx-unprivileged:1.29-alpine
COPY --from=gen /out/default.conf /etc/nginx/conf.d/default.conf
COPY --from=gen /out/html/ /usr/share/nginx/html/
COPY web/pywb.conf /etc/nginx/pywb.conf
