#!/usr/bin/env python3
"""Fill the archive's data folder from the repos listed in years.yaml.

Each round, for every repo in the table:

- warc: keep a shallow, sparse checkout of the collection's archive/ folder
  under repos/, pull its WARC files from Git LFS, link it as
  collections/<name>/archive, and build collections/<name>/indexes/index.cdxj
  when the set of WARC files changed.
- static and common: download the newest commit without blobs of 30MiB and
  over, write the files that are kept to
  static/.versions/<path>-<commit>-<rules>-<time>, and point the link
  static/<path> at it. The old version is removed afterwards.

A repo whose newest commit is already on the volume is left alone, so a round
with nothing new only asks GitHub for each repo's HEAD. A repo that fails is
logged and retried next round; the others carry on, and what is on the volume
keeps being served.

Environment:
  DATA_DIR            the data folder (default /data)
  YEARS_FILE          the table (default /app/years.yaml)
  ARCHIVE_GIT_BASE    where the repos are (default https://github.com/gathering)
  GITHUB_TOKEN        read-only token for the private repos (optional)
  ARCHIVES            only sync these paths or collection names, space
                      separated (default: all; "none": nothing)
  LOCAL_ARCHIVES_DIR  a non-empty <dir>/<collection>/archive is used instead of
                      the repo (default /local-archives)
  SYNC_INTERVAL       seconds between rounds; 0 runs one round and exits
  ALLOW_LFS_DOWNLOAD  where LOCAL_ARCHIVES_DIR exists (a local run), a WARC
                      collection missing there is only downloaded from Git LFS
                      when this is 1: it counts against the org's LFS quota
"""

import base64
import fcntl
import hashlib
import html
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse

DATA = os.environ.get("DATA_DIR", "/data")
YEARS_FILE = os.environ.get("YEARS_FILE", "/app/years.yaml")
GIT_BASE = os.environ.get("ARCHIVE_GIT_BASE", "https://github.com/gathering").rstrip("/")
TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
ONLY = os.environ.get("ARCHIVES", "").split()
LOCAL = os.environ.get("LOCAL_ARCHIVES_DIR", "/local-archives")
INTERVAL = int(os.environ.get("SYNC_INTERVAL", "0") or 0)
ALLOW_LFS = os.environ.get("ALLOW_LFS_DOWNLOAD", "") == "1"

# Static years only. WARC files are never filtered.
DROP_EXT = {
    "php", "phtm", "phtml", "flv", "f4v", "mp4", "m4v", "webm", "mov", "avi", "wmv",
    "mpg", "mpeg", "mp3", "wav", "ogg", "zip", "rar", "7z", "gz", "tar", "iso", "exe",
}
# Files of this size and larger are left out, except images and PDFs, which
# pages of tg08 to tg17 show as they are: they are kept up to MAX_SIZE_LARGE.
# git's blob:limit filter leaves out blobs of MAX_SIZE_LARGE and larger.
MAX_SIZE = 5 * 1024 * 1024
LARGE_EXT = {"jpg", "jpeg", "png", "gif", "pdf"}
MAX_SIZE_LARGE = 30 * 1024 * 1024
# Old CMS news items without their title: <lang>/news/<id>/<n>/
NEWS_DIR = re.compile(rb"^(en|no)/news/[0-9]+/[0-9]+$")
# Raise when export_tree writes something different from the same commit, so
# every static year is exported again
EXPORT_VERSION = "3"
# Seconds a git command may take: a stalled connection must not stop the loop
TIMEOUT = 3600
TIMEOUT_LFS = 4 * 3600


# This round's folder for half-done work, on the volume so that moving from it is
# a rename. Set by one_round.
scratch = ""


def log(msg):
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {msg}", flush=True)


class Failed(Exception):
    pass


# --- the table -------------------------------------------------------------

def read_years(path):
    """years.yaml, through years.py next to it"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(path)))
    import years
    return years.load(path)


def units(rows):
    """What to sync: one unit per WARC collection, and one per static path."""
    out = {}
    for r in rows:
        if r["type"] == "warc":
            name = r["subdir"].rstrip("/").split("/")[-1]
            u = out.setdefault(("warc", name), {"kind": "warc", "name": name, "repo": r["repo"],
                                                "subdir": r["subdir"].strip("/"), "paths": []})
            if u["repo"] != r["repo"] or u["subdir"] != r["subdir"].strip("/"):
                raise SystemExit(f"years.yaml: collection {name} comes from two places")
            u["paths"].append(r["path"])
        elif r["type"] in ("static", "common"):
            name = r["path"] or "_common"
            excludes = [e.encode() for e in r["exclude"]]
            out[("static", name)] = {"kind": "static", "name": name, "repo": r["repo"],
                                     "subdir": r["subdir"].strip("/").strip("."), "paths": [name],
                                     "exclude": excludes}
        else:
            raise SystemExit(f"years.yaml: unknown type {r['type']!r} for {r['path']}")
    return list(out.values())


def wanted(u):
    if not ONLY:
        return True
    if ONLY == ["none"]:
        return False
    return u["name"] in ONLY or any(p in ONLY for p in u["paths"])


# --- git -------------------------------------------------------------------

def git_env(lazy=True, auth=True):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_LFS_SKIP_SMUDGE="1")
    home = env.get("HOME", "")
    if not home or not os.access(home, os.W_OK):
        env["HOME"] = "/tmp"  # git and git-lfs write their config there
    cfg = [("safe.directory", "*"), ("gc.auto", "0"), ("advice.detachedHead", "false"),
           # Give up on a connection slower than 1kB/s for two minutes
           ("http.lowSpeedLimit", "1000"), ("http.lowSpeedTime", "120")]
    if TOKEN and auth:
        # In the environment, so the token is never in a command line or a .git/config
        u = urllib.parse.urlsplit(GIT_BASE)
        auth = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
        cfg.append((f"http.{u.scheme}://{u.netloc}/.extraheader", f"Authorization: Basic {auth}"))
    env["GIT_CONFIG_COUNT"] = str(len(cfg))
    for i, (k, v) in enumerate(cfg):
        env[f"GIT_CONFIG_KEY_{i}"] = k
        env[f"GIT_CONFIG_VALUE_{i}"] = v
    if not lazy:
        env["GIT_NO_LAZY_FETCH"] = "1"
    return env


AUTH_ERRORS = ("Authentication failed", "returned error: 401", "returned error: 403", "could not read Username")
token_rejected = False


def run(cmd, cwd=None, env=None, timeout=TIMEOUT, lazy=True):
    """Run a command and return its output. git gets the token; if GitHub turns
    the token down, the command is tried again without it, so an expired token
    still leaves the public repos working."""
    global token_rejected
    attempts = [env] if env else ([git_env(lazy, auth=False)] if token_rejected else
                                  [git_env(lazy)] + ([git_env(lazy, auth=False)] if TOKEN else []))
    for i, e in enumerate(attempts):
        try:
            p = subprocess.run(cmd, cwd=cwd, env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Failed(f"{' '.join(cmd[:3])}: no answer in {timeout}s")
        if p.returncode == 0:
            if i > 0 and not token_rejected:
                token_rejected = True
                log("WARNING: GitHub turned GITHUB_TOKEN down; going on without it (public repos only)")
            return p.stdout.decode(errors="replace")
        err = p.stderr.decode(errors="replace").strip().splitlines()
        msg = err[-1] if err else f"exit {p.returncode}"
        if not any(a in msg for a in AUTH_ERRORS) or i == len(attempts) - 1:
            break
    if any(a in msg for a in AUTH_ERRORS):
        msg = "no access: a private repo needs GITHUB_TOKEN" + (" with read access to it" if TOKEN else "")
    raise Failed(f"{' '.join(cmd[:3])}: {msg}")


def remote_head(repo):
    out = run(["git", "ls-remote", f"{GIT_BASE}/{repo}", "HEAD"]).split()
    if not out:
        raise Failed("ls-remote: no HEAD")
    return out[0]


# --- state -----------------------------------------------------------------

def state_path(u):
    return os.path.join(DATA, "state", f"{u['kind']}-{u['name']}")


def read_state(u):
    try:
        with open(state_path(u)) as f:
            return dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)
    except FileNotFoundError:
        return {}


def write_state(u, **values):
    s = read_state(u)
    s.update(values)
    tmp = state_path(u) + ".tmp"
    with open(tmp, "w") as f:
        f.writelines(f"{k}={v}\n" for k, v in sorted(s.items()))
    os.replace(tmp, state_path(u))


def replace_link(target, link):
    tmp = os.path.join(os.path.dirname(link), f".{os.path.basename(link)}.new")
    if os.path.lexists(tmp):
        os.remove(tmp)
    os.symlink(target, tmp)
    os.replace(tmp, link)


# --- WARC collections ------------------------------------------------------

LFS_POINTER = b"version https://git-lfs"


def warc_signature(archive):
    names = sorted(n for n in os.listdir(archive) if n.endswith((".warc.gz", ".warc")))
    if not names:
        raise Failed(f"no WARC files in {archive}")
    h, pointers = hashlib.sha256(), 0
    for n in names:
        with open(os.path.join(archive, n), "rb") as f:
            pointers += f.read(len(LFS_POINTER)) == LFS_POINTER
        h.update(f"{n}\0{os.path.getsize(os.path.join(archive, n))}\n".encode())
    if pointers:
        # A clone without its LFS files: indexing them would give an empty index
        raise Failed(f"{pointers} of {len(names)} WARC files in {archive} are Git LFS pointers, "
                     "not WARCs (run git lfs pull there)")
    return h.hexdigest()[:16], len(names)


def checkout_warc(u, st):
    """Bring repos/<repo> to the newest commit. Returns (archive folder, commit, changed)."""
    repo_dir = os.path.join(DATA, "repos", u["repo"])
    sparse = f"{u['subdir']}/archive"
    head = remote_head(u["repo"])
    if st.get("commit") == head and os.path.isdir(os.path.join(repo_dir, sparse)):
        return os.path.join(repo_dir, sparse), head, False
    if os.path.isdir(LOCAL) and not ALLOW_LFS:
        raise Failed(f"not in {LOCAL}/{u['name']}/archive, and downloading it from Git LFS counts "
                     "against the org's quota (tgno is several GB). Set ALLOW_LFS_DOWNLOAD=1 to do it")
    clear_locks(repo_dir)
    if not healthy(repo_dir):
        if os.path.isdir(os.path.join(repo_dir, ".git")):
            log(f"repos/{u['repo']}: its .git folder is broken, setting it up again (WARCs and LFS files kept)")
        init_checkout(repo_dir, f"{GIT_BASE}/{u['repo']}", sparse)
    run(["git", "fetch", "--quiet", "--depth", "1", "origin", head], cwd=repo_dir)
    run(["git", "reset", "--quiet", "--hard", head], cwd=repo_dir)
    run(["git", "lfs", "pull", "--include", f"{sparse}/**"], cwd=repo_dir, timeout=TIMEOUT_LFS)
    missing = [l for l in run(["git", "lfs", "ls-files", "--include", f"{sparse}/**"], cwd=repo_dir).splitlines()
               if re.match(r"^[0-9a-f]+ - ", l)]
    if missing:
        raise Failed(f"{len(missing)} LFS files are still pointers")
    run(["git", "gc", "--quiet", "--prune=now"], cwd=repo_dir)
    # Each WARC is in .git/lfs and in the checkout. Drop the LFS copies of WARCs
    # the repo no longer has.
    run(["git", "lfs", "prune"], cwd=repo_dir)
    archive = os.path.join(repo_dir, sparse)
    if not os.path.isdir(archive):
        raise Failed(f"{sparse} not in the repo")
    return archive, head, True


def clear_locks(repo_dir):
    """Remove git's lock files, left behind when a sync was stopped in the middle
    of a git command. Safe: this sync holds the volume's lock, so no other git
    runs here."""
    git_dir = os.path.join(repo_dir, ".git")
    for dirpath, _, filenames in os.walk(git_dir):
        if os.path.join(git_dir, "lfs", "objects") in dirpath:
            continue
        for f in filenames:
            if f.endswith(".lock"):
                os.remove(os.path.join(dirpath, f))


def healthy(repo_dir):
    """A checkout git can read, set up by init_checkout"""
    if not os.path.isdir(os.path.join(repo_dir, ".git")):
        return False
    try:
        run(["git", "rev-parse", "--verify", "--quiet", "HEAD"], cwd=repo_dir)
        return run(["git", "config", "remote.origin.url"], cwd=repo_dir).strip() != ""
    except Failed:
        return False


def init_checkout(repo_dir, url, sparse):
    """Set up repos/<repo> as a shallow, sparse, partial clone. Works on top of an
    existing folder: the WARCs stay in place, and the LFS store in .git/lfs is
    kept, so a repair downloads nothing again."""
    git_dir = os.path.join(repo_dir, ".git")
    lfs, kept = os.path.join(git_dir, "lfs"), os.path.join(scratch, "lfs-kept")
    shutil.rmtree(kept, ignore_errors=True)
    if os.path.isdir(lfs):
        os.replace(lfs, kept)
    shutil.rmtree(git_dir, ignore_errors=True)
    os.makedirs(repo_dir, exist_ok=True)
    run(["git", "init", "--quiet"], cwd=repo_dir)
    run(["git", "remote", "add", "origin", url], cwd=repo_dir)
    run(["git", "config", "remote.origin.promisor", "true"], cwd=repo_dir)
    run(["git", "config", "remote.origin.partialclonefilter", "blob:none"], cwd=repo_dir)
    run(["git", "sparse-checkout", "set", "--cone", sparse], cwd=repo_dir)
    if os.path.isdir(kept):
        os.replace(kept, lfs)


def build_index(u, archive):
    """Index the WARC files in a scratch collection, then move the index into place."""
    work = os.path.join(scratch, f"index-{u['name']}")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(os.path.join(work, "collections", u["name"], "indexes"))
    os.symlink(os.path.abspath(archive), os.path.join(work, "collections", u["name"], "archive"))
    run(["wb-manager", "reindex", u["name"]], cwd=work, env=dict(os.environ, HOME=git_env()["HOME"]),
        timeout=TIMEOUT_LFS)
    built = os.path.join(work, "collections", u["name"], "indexes", "index.cdxj")
    if not os.path.isfile(built) or os.path.getsize(built) == 0:
        raise Failed("wb-manager wrote no index, or an empty one")
    dest = os.path.join(DATA, "collections", u["name"], "indexes")
    os.makedirs(dest, exist_ok=True)
    os.replace(built, os.path.join(dest, "index.cdxj"))
    shutil.rmtree(work, ignore_errors=True)


def sync_warc(u):
    st = read_state(u)
    local = os.path.join(LOCAL, u["name"], "archive")
    if os.path.isdir(local) and os.listdir(local):
        archive, commit, changed = local, "local", st.get("commit") != "local"
        link = os.path.abspath(local)
    else:
        archive, commit, changed = checkout_warc(u, st)
        link = os.path.relpath(archive, os.path.join(DATA, "collections", u["name"]))
    coll = os.path.join(DATA, "collections", u["name"])
    os.makedirs(coll, exist_ok=True)
    if os.path.isdir(os.path.join(coll, "archive")) and not os.path.islink(os.path.join(coll, "archive")):
        shutil.rmtree(os.path.join(coll, "archive"))
    replace_link(link, os.path.join(coll, "archive"))
    sig, count = warc_signature(archive)
    indexed = st.get("index") == sig and os.path.isfile(os.path.join(coll, "indexes", "index.cdxj"))
    if not indexed:
        build_index(u, archive)
    write_state(u, commit=commit, index=sig)
    what = "updated" if changed or not indexed else "unchanged"
    return f"{what} ({commit[:12]}, {count} WARC files{', reindexed' if not indexed else ''})"


# --- static years ----------------------------------------------------------

def keep(path, size, excludes):
    """Whether a file of the repo is served. path is bytes, relative to the site root."""
    parts = path.split(b"/")
    # .htaccess, .DS_Store, ._* and such. Pages named just ".html" are real:
    # wget saved folder URLs that way in tg99.
    if any(p.startswith(b".") and p not in (b".html", b".htm") for p in parts):
        return False, "hidden"
    if path == b"README.md":
        return False, "repo notes"
    for e in excludes:
        if path == e or path.startswith(e + b"/"):
            return False, "excluded"
    ext = parts[-1].rsplit(b".", 1)[-1].lower().decode(errors="replace") if b"." in parts[-1] else ""
    if ext in DROP_EXT:
        return False, "type"
    if size >= (MAX_SIZE_LARGE if ext in LARGE_EXT else MAX_SIZE):
        return False, "size"
    return True, ""


def export_tree(bare, commit, subdir, out, excludes):
    """Write the kept files of commit:subdir to out. Returns counts per reason."""
    counts = {"kept": 0}
    entries = []
    env = git_env(lazy=False)
    ls = subprocess.run(["git", "ls-tree", "-r", "-l", "-z", "--full-tree", commit], cwd=bare, env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=TIMEOUT).stdout
    prefix = subdir.encode() + b"/" if subdir else b""
    for rec in ls.split(b"\0"):
        if not rec:
            continue
        meta, path = rec.split(b"\t", 1)
        mode, kind, oid, size = meta.split()
        if prefix and not path.startswith(prefix):
            continue
        path = path[len(prefix):]
        if kind != b"blob":
            counts["submodule"] = counts.get("submodule", 0) + 1
            continue
        # The clone has no blobs of MAX_SIZE_LARGE and over, so git cannot tell
        # their size
        ok, why = keep(path, int(size) if size.isdigit() else MAX_SIZE_LARGE, excludes)
        if not ok:
            counts[why] = counts.get(why, 0) + 1
            continue
        entries.append((mode, oid.decode(), path))

    root = os.fsencode(out)
    links = []
    cat = subprocess.Popen(["git", "cat-file", "--batch"], cwd=bare, env=env,
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        for mode, oid, path in entries:
            cat.stdin.write(oid.encode() + b"\n")
            cat.stdin.flush()
            header = cat.stdout.readline().split()
            if len(header) != 3 or header[1] != b"blob":
                raise Failed(f"blob {oid} not downloaded: {header}")
            data = cat.stdout.read(int(header[2]))
            cat.stdout.read(1)
            dest = os.path.join(root, path)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if mode == b"120000":
                links.append((dest, data))  # made when every file is in place
                continue
            with open(dest, "wb") as f:
                f.write(data)
            counts["kept"] += 1
    finally:
        cat.stdin.close()
        cat.wait()
    for k, v in make_links(root, links).items():
        counts[k] = counts.get(k, 0) + v
    counts["news redirects"] = write_news_redirects(root)
    return counts


def make_links(root, links):
    """Make the repo's symlinks (tg08's gallery thumbnails, for one), then remove
    every link that does not end on a file or folder inside the year. Checked on
    the finished tree, so a link through another link is caught too."""
    counts = {"kept": 0}
    for dest, target in links:
        if not target.startswith(b"/"):
            os.symlink(target, dest)
    inside = os.path.realpath(root) + b"/"
    removed = True
    while removed:  # removing one link can leave another pointing at nothing
        removed = False
        for dest, target in links:
            if not os.path.islink(dest):
                continue
            try:
                # strict: every part of the path must exist, as for the kernel
                real = os.path.realpath(dest, strict=True)
            except OSError:
                real = b""
            if not real.startswith(inside):
                os.remove(dest)
                removed = True
    for dest, target in links:
        if os.path.islink(dest):
            counts["kept"] += 1
        else:
            counts["link outside or broken"] = counts.get("link outside or broken", 0) + 1
    return counts


def write_news_redirects(root):
    """Give <lang>/news/<id>/<n>/ an index.html that sends the reader to the news
    item with its title: the only page or folder in it."""
    n = 0
    for lang in (b"en", b"no"):
        news = os.path.join(root, lang, b"news")
        if not os.path.isdir(news):
            continue
        for dirpath, dirnames, filenames in os.walk(news):
            rel = os.path.relpath(dirpath, root)
            if not NEWS_DIR.match(rel) or b"index.html" in filenames:
                continue
            pages = [f for f in filenames if f.endswith(b".html") or b"." not in f]
            pages += [d + b"/" for d in dirnames]
            if len(pages) != 1:
                continue
            href = urllib.parse.quote(pages[0])
            # Some old file names are Latin-1, not UTF-8
            title = html.escape(pages[0].decode("utf-8", "replace").rstrip("/"))
            with open(os.path.join(dirpath, b"index.html"), "w", encoding="utf-8") as f:
                f.write(f'<!doctype html>\n<meta charset="utf-8">\n<title>{title}</title>\n'
                        f'<meta http-equiv="refresh" content="0; url={href}">\n'
                        f'<link rel="canonical" href="{href}">\n<a href="{href}">{title}</a>\n')
            n += 1
    return n


def static_rules(u):
    """What decides the export besides the commit. When it changes, the year is
    exported again even if its repo did not change."""
    text = "\n".join([EXPORT_VERSION, u["subdir"], ",".join(sorted(e.decode() for e in u["exclude"])),
                      ",".join(sorted(DROP_EXT)), str(MAX_SIZE),
                      ",".join(sorted(LARGE_EXT)), str(MAX_SIZE_LARGE)])
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def sync_static(u):
    st = read_state(u)
    link = os.path.join(DATA, "static", u["name"])
    head = remote_head(u["repo"])
    rules = static_rules(u)
    if st.get("commit") == head and st.get("rules") == rules and os.path.isdir(link):
        return f"unchanged ({head[:12]})"
    bare = os.path.join(scratch, f"{u['name']}.git")
    shutil.rmtree(bare, ignore_errors=True)
    run(["git", "clone", "--quiet", "--bare", "--depth", "1", f"--filter=blob:limit={MAX_SIZE_LARGE}",
         f"{GIT_BASE}/{u['repo']}", bare])
    commit = run(["git", "rev-parse", "HEAD"], cwd=bare).strip()
    # A new folder every time, so the one being served is never written to
    version = f"{u['name']}-{commit[:12]}-{rules}-{int(time.time())}"
    out = os.path.join(DATA, "static", ".versions", version)
    os.makedirs(out)
    counts = export_tree(bare, commit, u["subdir"], out, u["exclude"])
    replace_link(os.path.join(".versions", version), link)
    for old in os.listdir(os.path.join(DATA, "static", ".versions")):
        if old.rsplit("-", 3)[0] == u["name"] and old != version:
            shutil.rmtree(os.path.join(DATA, "static", ".versions", old), ignore_errors=True)
    shutil.rmtree(bare, ignore_errors=True)
    write_state(u, commit=commit, rules=rules)
    dropped = ", ".join(f"{v} {k}" for k, v in sorted(counts.items()) if k != "kept" and v)
    return f"updated ({commit[:12]}, {counts['kept']} files{'; dropped or added: ' + dropped if dropped else ''})"


# --- rounds ----------------------------------------------------------------

def prune(all_units):
    """Remove collections, static years and checkouts no longer in the table."""
    names = {(u["kind"], u["name"]) for u in all_units}
    repos = {u["repo"] for u in all_units if u["kind"] == "warc"}
    for kind, folder in (("warc", "collections"), ("static", "static")):
        d = os.path.join(DATA, folder)
        for n in os.listdir(d):
            if n.startswith(".") or (kind, n) in names:
                continue
            p = os.path.join(d, n)
            log(f"{n}: not in years.yaml any more, removing")
            os.remove(p) if os.path.islink(p) else shutil.rmtree(p)
            st = os.path.join(DATA, "state", f"{kind}-{n}")
            if os.path.exists(st):
                os.remove(st)
    versions = os.path.join(DATA, "static", ".versions")
    live = {os.path.basename(os.readlink(os.path.join(DATA, "static", n)))
            for n in os.listdir(os.path.join(DATA, "static"))
            if os.path.islink(os.path.join(DATA, "static", n))}
    for v in os.listdir(versions):
        if v not in live:
            shutil.rmtree(os.path.join(versions, v), ignore_errors=True)
    for r in os.listdir(os.path.join(DATA, "repos")):
        if r not in repos:
            log(f"repos/{r}: not in years.yaml any more, removing")
            shutil.rmtree(os.path.join(DATA, "repos", r), ignore_errors=True)


def new_scratch():
    """Remove what earlier rounds left in tmp/, and return a new folder there.
    What cannot be removed is logged and tried again next round: it must not
    stop the sync, and nothing in the new folder can collide with it."""
    tmp = os.path.join(DATA, "tmp")
    for n in os.listdir(tmp):
        p = os.path.join(tmp, n)
        shutil.rmtree(p, ignore_errors=True)  # as much as possible
        try:
            if os.path.lexists(p):  # again, for the reason
                shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)
        except OSError as e:
            log(f"tmp/{n}: left over from an earlier round and cannot be removed: {e}")
    return tempfile.mkdtemp(prefix="round-", dir=tmp)


def one_round():
    global token_rejected, scratch
    token_rejected = False  # GitHub may have turned it down only for a moment
    all_units = units(read_years(YEARS_FILE))
    for d in ("collections", "static/.versions", "repos", "state", "tmp"):
        os.makedirs(os.path.join(DATA, d), exist_ok=True)
    lock = open(os.path.join(DATA, ".sync.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("another sync is running, skipping this round")
        return True
    scratch = new_scratch()
    ok, done, failed, round_started = True, 0, 0, time.monotonic()
    for u in all_units:
        if not wanted(u):
            continue
        label = u["name"] if u["kind"] == "static" else f"{u['name']} ({' '.join(u['paths'])})"
        started = time.monotonic()
        try:
            result = (sync_warc if u["kind"] == "warc" else sync_static)(u)
            log(f"{label}: {result} in {time.monotonic() - started:.0f}s")
            done += 1
        except Failed as e:
            ok, failed = False, failed + 1
            log(f"{label}: FAILED: {e}")
        except Exception as e:  # a bug or a surprise in one repo must not stop the others
            ok, failed = False, failed + 1
            log(f"{label}: FAILED: {type(e).__name__}: {e}")
    if not ONLY:
        prune(all_units)
    # One line per round, to alert on: a round that never ends has none
    log(f"round done: {done} ok, {failed} failed, in {time.monotonic() - round_started:.0f}s")
    lock.close()
    return ok


def stop(signum, frame):
    # Stop at once when the pod is stopped. subprocess.run kills the git command
    # it is waiting for; what it left half done is repaired next round.
    log("stopping")
    sys.exit(0)


def main():
    signal.signal(signal.SIGTERM, stop)
    os.umask(0o022)  # web and pywb run as other users and only read
    while True:
        ok = one_round()
        if INTERVAL <= 0:
            sys.exit(0 if ok else 1)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
