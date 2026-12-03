# nginx for archive.tg.no: the landing page, the static years, and the way into
# pywb. Its config is made from years.yaml.
FROM python:3.15-alpine@sha256:0f9552bb28711333da16915ec146f5e6bb44a7fdac9ced15dc17c2e0206346dd AS gen
COPY years.yaml years.py web/requirements.txt /src/
RUN pip install --no-cache-dir -r /src/requirements.txt
COPY web/ /src/web/
RUN python3 /src/web/gen.py /src/years.yaml /src/web /out

FROM nginx/nginx-unprivileged:1.31-alpine@sha256:2f67b750ab262c5821e067286dd0dc1adaee0ee8418fbe4956e751ac614b668a
COPY --from=gen /out/default.conf /etc/nginx/conf.d/default.conf
COPY --from=gen /out/html/ /usr/share/nginx/html/
COPY web/pywb.conf /etc/nginx/pywb.conf
# From gathering/tgno-frontend, public/images/tglogo-color.png
COPY web/tglogo-color.png /usr/share/nginx/html/
