# nginx for archive.tg.no: the landing page, the static years, and the way into
# pywb. Its config is made from years.yaml.
FROM python:3.15-alpine@sha256:13776e2caf0d34b5e76aedb7cec8682d4912b694e2cfda15ec7391124c1d211b AS gen
COPY years.yaml years.py web/requirements.txt /src/
RUN pip install --no-cache-dir -r /src/requirements.txt
COPY web/ /src/web/
RUN python3 /src/web/gen.py /src/years.yaml /src/web /out

FROM nginx/nginx-unprivileged:1.31-alpine@sha256:7ed6972cf804e680256d3dabe6e60e74eb47ea5ca385e9bb82e49d534cc9d6c5
COPY --from=gen /out/default.conf /etc/nginx/conf.d/default.conf
COPY --from=gen /out/html/ /usr/share/nginx/html/
COPY web/pywb.conf /etc/nginx/pywb.conf
# From gathering/tgno-frontend, public/images/tglogo-color.png
COPY web/tglogo-color.png /usr/share/nginx/html/
