"""Read and check years.yaml. Used by wayback/sync.py and web/gen.py.

load(path) returns one dict per year, plus one for the shared folders (path "",
type "common"), each with: path, title, type, repo, subdir (the folder in the
repo: "" for the repo's root, or the warc collection), url, time and exclude (a
list). A mistake in the file stops with a message that names the year.
"""

import re

import yaml

PATH = re.compile(r"^tg[0-9]{2}$")
TIME = re.compile(r"^[0-9]{4,14}$")


class YearsError(SystemExit):
    pass


def _fail(where, msg):
    raise YearsError(f"years.yaml: {where}: {msg}")


def _strings(where, value, field):
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip("/") for v in value):
        _fail(where, f"{field} must be a list of folders")
    return [v.strip("/") for v in value]


def load(path):
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if set(data) - {"common", "years"}:
        _fail("top", f"unknown keys {sorted(set(data) - {'common', 'years'})}")

    rows = []
    common = data.get("common")
    if common:
        if not isinstance(common.get("repo"), str):
            _fail("common", "repo is missing")
        rows.append({"path": "", "title": "", "type": "common", "repo": common["repo"],
                     "subdir": "", "url": "", "time": "",
                     "exclude": _strings("common", common.get("exclude"), "exclude")})

    seen = set()
    for y in data.get("years") or []:
        p = y.get("path")
        where = p or "a year without a path"
        if not isinstance(p, str) or not PATH.match(p):
            _fail(where, "path must be tg and two digits, such as tg05")
        if p in seen:
            _fail(where, "listed twice")
        seen.add(p)
        if not isinstance(y.get("title"), str) or not y["title"].strip():
            _fail(where, "title is missing")
        kind = y.get("type")
        if kind == "static":
            allowed = {"path", "title", "type", "repo", "exclude"}
            row = {"repo": y.get("repo") or f"go-archive-{p}", "subdir": "", "url": "", "time": "",
                   "exclude": _strings(where, y.get("exclude"), "exclude")}
        elif kind == "warc":
            allowed = {"path", "title", "type", "repo", "collection", "url", "time"}
            for field in ("repo", "collection", "url", "time"):
                if not isinstance(y.get(field), str) or not y[field]:
                    _fail(where, f"{field} is missing" + (' (quote it: time: "20260405")'
                                                          if field == "time" and y.get(field) else ""))
            if not TIME.match(y["time"]):
                _fail(where, "time must be 4 to 14 digits, YYYYMMDDhhmmss")
            if not re.match(r"^https?://[^/]+/", y["url"]):
                _fail(where, "url must be a whole URL, such as https://www.tg.no/")
            row = {"repo": y["repo"], "subdir": y["collection"].strip("/"), "url": y["url"],
                   "time": y["time"], "exclude": []}
        else:
            _fail(where, "type must be static or warc")
        unknown = set(y) - allowed
        if unknown:
            _fail(where, f"unknown keys for a {kind} year: {sorted(unknown)}")
        row.update({"path": p, "title": y["title"].strip(), "type": kind})
        rows.append(row)

    # Years that share a collection must name it the same way
    where_from = {}
    for r in rows:
        if r["type"] == "warc":
            name = r["subdir"].split("/")[-1]
            if where_from.setdefault(name, (r["repo"], r["subdir"])) != (r["repo"], r["subdir"]):
                _fail(r["path"], f"collection {name} is also in {where_from[name][0]}:{where_from[name][1]}")
    return rows
