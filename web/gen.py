#!/usr/bin/env python3
"""Make the nginx config and the landing page from years.yaml.

    gen.py <years.yaml> <web dir> <out dir>

Writes <out>/default.conf and <out>/html/{index,404,410}.html. Run when the
image is built (web/Dockerfile).

Each year gets a location from its type. Rules that only one year needs, taken
from the old server's .htaccess files and Apache config, are in
web/years/<path>.conf and go inside that year's location; web/years/_common.conf
goes in the location for the shared folders.
"""

import html
import os
import sys

# Answered with 410: the archive does not keep these (see sync.py)
DROP_EXT = ("php|phtm|phtml|flv|f4v|mp4|m4v|webm|mov|avi|wmv|mpg|mpeg|mp3|wav|ogg"
            "|zip|rar|7z|gz|tar|iso|exe")

STATIC = "/data/static"

# Crawlers that collect training data, by the names their owners publish
AI_CRAWLERS = ["GPTBot", "CCBot", "ClaudeBot", "anthropic-ai", "Google-Extended", "Applebot-Extended",
               "PerplexityBot", "Bytespider", "Meta-ExternalAgent", "Amazonbot", "cohere-ai",
               "Diffbot", "omgili", "ImagesiftBot"]
ROBOTS = ("User-agent: *\\nAllow: /\\n\\n"
          + "".join(f"User-agent: {a}\\n" for a in AI_CRAWLERS) + "Disallow: /\\n")
PAGES = "/usr/share/nginx/html"


def read_years(path):
    """years.yaml, through years.py next to it"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(path)))
    import years
    return years.load(path)


def snippet(web, name, indent):
    p = os.path.join(web, "years", f"{name}.conf")
    if not os.path.exists(p):
        return ""
    text = open(p, encoding="utf-8").read().rstrip()
    return "\n".join((indent + l) if l.strip() else "" for l in text.splitlines()) + "\n"


def static_rules(indent):
    i = indent
    return (f"{i}# Hidden files (but pages named .html, see sync.py), and the old open\n"
            f"{i}# redirect for sponsor links\n"
            f'{i}location ~ "/\\.(?!html?$)" {{ return 404; }}\n'
            f"{i}location ~ ^/tg[0-9][0-9]/redir/ {{ return 404; }}\n"
            f"{i}# File types the archive does not keep\n"
            f"{i}location ~* \\.({DROP_EXT})$ {{ return 410; }}\n")


# Redirects that carry the rest of the URL use $request_uri, which is still
# encoded as the reader sent it (with its query string): %3F and spaces stay
# encoded, where rewrite and $uri would decode them. The ingress in the
# cluster merges slashes, so https:// arrives as https:/ and the redirects to
# a whole URL put the second slash back.
def warc_location(r, collections):
    p, t, url = r["path"], r["time"], r["url"]
    out = [f"    # {r['title']}: replayed by pywb from the {r['coll']} collection"]
    out.append(f"    location = /{p} {{ return 302 /all/{t}/{url}$is_args$args; }}")
    out.append(f"    location ^~ /{p}/ {{")
    if p in collections:
        out.append("        # Links pywb made when this was its own collection: /<path>/<time>/<url>")
        out.append(f'        if ($request_uri ~ "^/{p}/([0-9]{{4,14}}[a-z_]*|\\*)/(https?:)/+(.*)$") {{ return 301 /all/$1/$2//$3; }}')
        out.append(f'        if ($request_uri ~ "^/{p}/(https?:)/+(.*)$") {{ return 301 /all/$1//$2; }}')
    out.append(f'        if ($request_uri ~ "^/{p}/(.*)$") {{ return 302 /all/{t}/{url}$1; }}')
    out.append("        return 404;")
    out.append("    }")
    return "\n".join(out) + "\n"


def static_location(r, web):
    p = r["path"]
    body = snippet(web, p, "        ")
    out = [f"    # {r['title']}: files"]
    out.append(f"    location = /{p} {{ return 301 /{p}/$is_args$args; }}")
    out.append(f"    location ^~ /{p}/ {{")
    out.append(static_rules("        ").rstrip("\n"))
    if body:
        out.append(f"        # From web/years/{p}.conf")
        out.append(body.rstrip("\n"))
    if "try_files" not in body:
        out.append("        try_files $uri $uri/ $uri.html @html_slash;")
    out.append("    }")
    return "\n".join(out) + "\n"


def config(rows, web):
    warc = [r for r in rows if r["type"] == "warc"]
    static = [r for r in rows if r["type"] == "static"]
    for r in warc:
        r["coll"] = r["subdir"].rstrip("/").split("/")[-1]
    paths = {r["path"] for r in rows}
    collections = {r["coll"] for r in warc}

    # Collections that are not a path of their own (tgno): old links go to /all/,
    # and the bare collection to its newest year
    extra = ""
    for c in sorted(collections - paths):
        newest = max((r for r in warc if r["coll"] == c), key=lambda r: r["time"])
        extra += (f"    # Links pywb made to the {c} collection: /{c}/<time>/<url>\n"
                  f"    location = /{c} {{ return 302 /{newest['path']}/; }}\n"
                  f"    location = /{c}/ {{ return 302 /{newest['path']}/; }}\n"
                  f"    location ^~ /{c}/ {{\n"
                  f'        if ($request_uri ~ "^/{c}/([^/]+)/(https?:)/+(.*)$") {{ return 301 /all/$1/$2//$3; }}\n'
                  f'        if ($request_uri ~ "^/{c}/(https?:)/+(.*)$") {{ return 301 /all/$1//$2; }}\n'
                  f'        if ($request_uri ~ "^/{c}/(.*)$") {{ return 301 /all/$1; }}\n'
                  f"        return 404;\n"
                  f"    }}\n")

    common = snippet(web, "_common", "        ")
    out = f"""# Made from years.yaml by web/gen.py when the image is built. Do not edit.

map $http_x_forwarded_proto $archive_proto {{
    default $http_x_forwarded_proto;
    ""      $scheme;
}}

server {{
    listen 8080;
    listen [::]:8080;
    server_name _;
    server_tokens off;

    # Redirects name only the path, never http:// or port 8080
    absolute_redirect off;
    # Replay URLs hold a whole URL: /all/<time>/https://...
    merge_slashes off;

    root {STATIC};
    # The sync keeps only links that end inside their year; this guards against
    # any other (static/<path> itself is a link, owned like its target)
    disable_symlinks if_not_owner from=$document_root;
    index index.html index.htm;
    # Old sites have pages without an extension; Apache sent no type for them
    default_type text/html;
    add_header Cache-Control must-revalidate;
    # Kept out of search engines: every answer, pywb's and errors too, says not
    # to index it. A location with an add_header of its own would drop this.
    add_header X-Robots-Tag "noindex, nofollow, noarchive" always;

    error_page 404 /_archive/404.html;
    error_page 410 /_archive/410.html;
    # A folder without an index page
    error_page 403 =404 /_archive/404.html;

    location = / {{ root {PAGES}; try_files /index.html =404; }}
    location = /index.html {{ return 301 /; }}
    location ^~ /_archive/ {{ root {PAGES}; rewrite ^/_archive/(.*)$ /$1 break; }}
    location = /healthz {{ access_log off; default_type text/plain; return 200 "ok\\n"; }}
    # Search engines may fetch everything, so they see X-Robots-Tag above: a
    # page they may not fetch can still be listed, from links to it. Crawlers
    # that collect training data ignore noindex, so they are turned away here.
    location = /robots.txt {{ default_type text/plain; return 200 "{ROBOTS}"; }}

    # pywb: replay, and its own scripts and styles
    location ^~ /all/ {{ include /etc/nginx/pywb.conf; }}
    location ^~ /static/ {{ include /etc/nginx/pywb.conf; }}

    # /TG26 is /tg26
    location ~ ^/(?:TG|Tg|tG)[0-9][0-9](/|$) {{
        if ($request_uri ~ "^/..([0-9][0-9])(.*)$") {{ return 301 /tg$1$2; }}
        return 404;
    }}

{extra}
"""
    for r in rows:
        if r["type"] == "warc":
            out += "\n" + warc_location(r, collections)
        elif r["type"] == "static":
            out += "\n" + static_location(r, web)

    out += f"""
    # The folders the old sites shared, at the root (go-archive-common).
    # Anything else, an unknown year too, is a 404.
    location / {{
        root {STATIC}/_common;
{static_rules("        ").rstrip()}
{("        # From web/years/_common.conf" + chr(10) + common.rstrip()) if common else ""}
        try_files $uri $uri/ @leaked;
    }}

    # A page of a static year saved as <name>.html and linked as <name>/, which
    # the old sites' CMSs did. try_files above has already tried <name> and
    # <name>.html.
    location @html_slash {{
        rewrite "^(/tg[0-9][0-9]/.*[^/])/$" $1.html last;
        return 404;
    }}

    # A replayed page whose own scripts ask for a path at the root, such as
    # /api/...: pywb finds it in the archive from the page in the Referer
    location @leaked {{
        if ($http_referer !~ "/all/[0-9*]") {{ return 404; }}
        include /etc/nginx/pywb.conf;
    }}
}}
"""
    return out


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow, noarchive">
<title>{title}</title>
<style>
  body {{ margin: 0; background: #212529; color: #f8f9fa; font: 16px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
  main {{ max-width: 46rem; margin: 0 auto; padding: 1rem; }}
  h1 {{ font-size: 2rem; font-weight: 500; margin: 1rem 0; }}
  .logo {{ display: block; margin: 2rem 0 .5rem; }}
  .logo img {{ display: block; width: 100%; max-width: 20rem; height: auto; }}
  p {{ color: #ced4da; }}
  a {{ color: #8ab4f8; }}
  ul {{ list-style: none; margin: 0; padding: 0; border: 1px solid #495057; border-radius: .25rem; }}
  li a {{ display: block; padding: .75rem 1.25rem; color: #212529; background: #fff; text-decoration: none; border-bottom: 1px solid #dee2e6; }}
  li:last-child a {{ border-bottom: 0; }}
  li a:hover, li a:focus {{ background: #e9ecef; }}
</style>
</head>
<body>
<main>
{body}
</main>
</body>
</html>
"""


def landing(rows):
    items = []
    for r in sorted((r for r in rows if r["type"] in ("static", "warc")), key=year_key, reverse=True):
        items.append(f'<li><a href="/{r["path"]}/">{html.escape(r["title"])}</a></li>')
    body = ('<a class="logo" href="/"><img src="/_archive/tglogo-color.png" width="996" height="219" '
            'alt="The Gathering"></a>\n'
            "<h1>Archive</h1>\n"
            "<ul>\n" + "\n".join(items) + "\n</ul>")
    return PAGE.format(title="The Gathering - The Archive", body=body)


def year_key(r):
    yy = int(r["path"][2:4])
    return yy + (1900 if yy >= 90 else 2000)


def main():
    years, web, out = sys.argv[1:4]
    rows = read_years(years)
    os.makedirs(os.path.join(out, "html"), exist_ok=True)
    with open(os.path.join(out, "default.conf"), "w", encoding="utf-8") as f:
        f.write(config(rows, web))
    with open(os.path.join(out, "html", "index.html"), "w", encoding="utf-8") as f:
        f.write(landing(rows))
    with open(os.path.join(out, "html", "404.html"), "w", encoding="utf-8") as f:
        f.write(PAGE.format(title="Not found - The Gathering Archive",
                            body="<h1>Not found</h1>\n<p>The archive has no page at this address.</p>\n"
                                 '<p><a href="/">See every year in the archive</a></p>'))
    with open(os.path.join(out, "html", "410.html"), "w", encoding="utf-8") as f:
        f.write(PAGE.format(title="Not kept - The Gathering Archive",
                            body="<h1>Not kept</h1>\n<p>The archive does not keep videos, sound, "
                                 "archives and other large files from the old websites, so this file "
                                 "is not here.</p>\n"
                                 '<p><a href="/">See every year in the archive</a></p>'))


if __name__ == "__main__":
    main()
