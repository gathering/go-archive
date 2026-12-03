# nginx for archive.tg.no: the landing page, the static years, and the way into
# pywb. Its config is made from years.yaml.
FROM python:3.15-alpine@sha256:0f9552bb28711333da16915ec146f5e6bb44a7fdac9ced15dc17c2e0206346dd AS gen
COPY years.yaml years.py web/requirements.txt /src/
RUN pip install --no-cache-dir -r /src/requirements.txt
COPY web/ /src/web/
RUN python3 /src/web/gen.py /src/years.yaml /src/web /out

FROM nginx/nginx-unprivileged:1.30-alpine@sha256:00dd7b9d89a7683b2681184cbaa9535aa98d93d3a138ddd9ad323a16f000e35c
COPY --from=gen /out/default.conf /etc/nginx/conf.d/default.conf
COPY --from=gen /out/html/ /usr/share/nginx/html/
COPY web/pywb.conf /etc/nginx/pywb.conf
# From gathering/tgno-frontend, public/images/tglogo-color.png
COPY web/tglogo-color.png /usr/share/nginx/html/
