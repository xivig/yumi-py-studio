"""
iso_resolver.py
────────────────
Resolves an entry from iso_sources.json into a real, currently-live direct
download URL — without hardcoding version numbers that go stale.

Design note: this file is intentionally separate from distros.json. That
file's `dl` field is a "learn more" / official homepage link meant for a
human to click; iso_sources.json is a machine-readable overlay that says
"and here specifically is how a script can fetch the actual bytes, if at
all." Keeping them apart means distros.json doesn't need to change, and
iso_sources.json can be regenerated / hand-edited independently as sites
change.

Four resolver types:

  direct_file
      The URL in the config already points straight at a real .iso/.exe.
      Used as-is. Cheapest and fastest, but a few of these have a version
      number baked into the filename (e.g. drweb-livedisk-900-cd.iso) and
      will silently 404 once the vendor bumps it — worth a periodic
      liveness re-check (see check_all_liveness below).

  sourceforge_latest
      SourceForge provides a permanent convenience endpoint,
      .../files/latest/download, which always 302-redirects to whichever
      file the project most recently uploaded. This is the single biggest
      category (39 of 131 distros here) and needs no per-distro
      maintenance — SourceForge maintains the "latest" pointer for us.
      Caveat: if a project's last upload wasn't actually the ISO (e.g. a
      README or signature file), this will fetch the wrong thing. Low
      risk in practice but worth spot-checking.

  dirtree
      Crawls a standard Apache/nginx directory index (the kind you get
      at releases.ubuntu.com, cdimage.ubuntu.com, download.fedoraproject.org,
      cdimage.kali.org, etc.), at each hop preferring the
      highest-numbered subfolder, until it finds a filename matching the
      distro's existing `pattern` glob from distros.json. This is what
      lets us avoid hardcoding "24.04.4" anywhere: we just always look at
      whatever's actually there right now.

  unsupported
      No resolver exists — either the distro's official distribution
      channel is a marketing page with no stable underlying path we've
      verified (most of the 79 "landing_page" distros.json entries), or
      there's genuinely no source at all. No Download button should be
      shown for these; Browse-for-ISO remains the only path.

Only urllib (stdlib) is used deliberately — no extra dependency to bundle
into the portable build.
"""

from __future__ import annotations
try:
    from yumi_engine.errlog import ignored
except ImportError:          # used without the yumi_engine folder
    def ignored(note=""):
        pass

import fnmatch
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any, Optional

DEFAULT_MIN_ISO_BYTES = 1024 * 1024  # Reject <1 MiB error/redirect pages masquerading as ISOs
_HTML_SNIFF_RE = re.compile(rb"^\s*(<!doctype\s+html|<html\b|<head\b|<script\b|<title\b|<\?xml\b)", re.I)
_BINARY_IMAGE_EXTS = (".iso", ".img", ".zip", ".7z", ".rar", ".tar.gz", ".img.xz", ".img.gz", ".img.zst")

USER_AGENT = "YUMI-GUI-ISO-Downloader/1.0 (+https://github.com/) Python-urllib"
# SourceForge decides between "302 straight to a mirror" and "HTML page with a
# 5-second countdown" by looking at the User-Agent: command-line downloaders
# (wget/curl) get the redirect, anything else gets the countdown page. The
# countdown page is a 200 OK full of HTML, so a downloader that doesn't send a
# CLI-style UA never receives the ISO. Use one for sourceforge.net / sf.net hosts.
SOURCEFORGE_USER_AGENT = "Wget/1.21.4"
DEFAULT_TIMEOUT = 20


def user_agent_for(url: str) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host == "sourceforge.net" or host.endswith(".sourceforge.net") or host.endswith(".sf.net"):
        return SOURCEFORGE_USER_AGENT
    return USER_AGENT


class ResolveError(Exception):
    """Raised when a configured resolver can't find/confirm a real file."""


# ── SSL / portable-Python note ───────────────────────────────────────────────
# Portable or from-source Python builds (e.g. the manylinux2014 "-legacy" build) can ship
# an OpenSSL with no usable CA bundle, which makes every HTTPS request fail with a cert
# verify error. _open() therefore passes an explicit context from _ssl_context() below.


class _LinkExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            for k, v in attrs:
                if k == "href" and v:
                    self.hrefs.append(v)


# The host app (yumi_gui.py) sets this to its own _https_context() so there is a single
# source of truth for the CA bundle. If it is not set (standalone use), _ssl_context()
# below builds one the same way.
HTTPS_CONTEXT_FACTORY = None
_CTX_CACHE = None

_SYSTEM_CA_FILES = (
    "/etc/ssl/certs/ca-certificates.crt",  # Debian/Ubuntu/Mint
    "/etc/pki/tls/certs/ca-bundle.crt",    # RHEL/CentOS/Fedora
    "/etc/ssl/cert.pem",                   # Alpine, some others
    "/etc/ssl/ca-bundle.pem",              # openSUSE
    "/etc/pki/tls/cacert.pem",             # older RHEL-family
)


def _ssl_context():
    """SSL context with a CA bundle that exists on THIS machine.

    The manylinux2014 ("-legacy") build ships its own OpenSSL whose compiled-in CA path
    points at the build container, so the stdlib default context fails every HTTPS request
    with CERTIFICATE_VERIFY_FAILED. Order: the app's shared context, certifi, well-known
    system bundles, then the stdlib default."""
    global _CTX_CACHE
    if _CTX_CACHE is not None:
        return _CTX_CACHE
    ctx = None
    if HTTPS_CONTEXT_FACTORY is not None:
        try:
            ctx = HTTPS_CONTEXT_FACTORY()
        except Exception:
            ctx = None
    if ctx is None:
        try:
            import certifi
            import os
            cafile = certifi.where()
            if cafile and os.path.isfile(cafile) and os.path.getsize(cafile) > 0:
                ctx = ssl.create_default_context(cafile=cafile)
        except Exception:
            ctx = None
    if ctx is None:
        import os
        for cand in _SYSTEM_CA_FILES:
            if os.path.isfile(cand):
                try:
                    ctx = ssl.create_default_context(cafile=cand)
                    break
                except Exception:
                    ignored()
    if ctx is None:
        ctx = ssl.create_default_context()
    _CTX_CACHE = ctx
    return ctx


def _open(url: str, timeout: int = DEFAULT_TIMEOUT, method: str = "GET", extra_headers: Optional[dict] = None):
    headers = {"User-Agent": user_agent_for(url)}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, headers=headers, method=method)
    return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())


def looks_like_html_payload(sample: bytes, content_type: str = "") -> bool:
    """True when response headers or leading bytes look like an HTML page rather
    than a binary ISO/image/archive (e.g. Cloudflare block or SourceForge HTML)."""
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    if ct in ("text/html", "application/xhtml+xml"):
        return True
    if sample:
        if _HTML_SNIFF_RE.match(sample[:512]):
            return True
    return False


def check_url_health(url: str, timeout: int = 15, expect_binary: bool = True) -> dict:
    """Check whether *url* is reachable, not serving an HTML error page, and
    whether the server advertises byte-range resume + Content-Length."""
    out: dict[str, Any] = {
        "url": url,
        "final_url": url,
        "ok": False,
        "status": 0,
        "content_type": "",
        "content_length": 0,
        "supports_range": False,
        "html_masquerade": False,
        "error": "",
    }
    try:
        # Request first 512 bytes so SourceForge/mirrors resolve redirects AND reveal
        # HTML masquerading pages without downloading gigabytes.
        with _open(url, timeout=timeout, extra_headers={"Range": "bytes=0-511"}) as resp:
            out["status"] = getattr(resp, "status", 200) or 200
            out["final_url"] = resp.geturl()
            out["content_type"] = resp.headers.get("Content-Type", "") or ""
            cr = resp.headers.get("Content-Range", "") or ""
            cl = resp.headers.get("Content-Length", "") or ""
            if "/" in cr:
                try:
                    out["content_length"] = int(cr.rsplit("/", 1)[-1])
                    out["supports_range"] = True
                except ValueError:
                    pass
            elif cl.isdigit():
                out["content_length"] = int(cl)
            accept_ranges = (resp.headers.get("Accept-Ranges", "") or "").lower()
            if "bytes" in accept_ranges:
                out["supports_range"] = True
            head_sample = resp.read(512)
            html_hit = expect_binary and looks_like_html_payload(head_sample, out["content_type"])
            out["html_masquerade"] = html_hit
            if html_hit:
                out["error"] = f"URL returned HTML instead of binary image ({out['content_type'] or 'sniffed HTML'})"
            else:
                out["ok"] = 200 <= out["status"] < 400
    except urllib.error.HTTPError as e:
        out["status"] = e.code
        out["error"] = f"HTTP {e.code}"
    except Exception as e:
        out["error"] = str(e)
    return out


def check_source_health(entry: dict, timeout: int = 15) -> dict:
    """Resolve an iso_sources.json entry (including mirror fallbacks) and check
    its live download health + provenance."""
    try:
        candidates = resolve_candidates(entry)
    except ResolveError as e:
        return {"ok": False, "error": str(e), "candidates": []}
    checked = []
    for meta in candidates:
        health = check_url_health(meta["url"], timeout=timeout)
        health.update({"provenance": meta})
        checked.append(health)
        if health["ok"]:
            return {"ok": True, "primary": health, "candidates": checked}
    last_err = checked[-1]["error"] if checked else "No candidate URLs resolved"
    return {"ok": False, "error": last_err, "candidates": checked}


def _fetch_links(url: str, timeout: int = DEFAULT_TIMEOUT) -> list[str]:
    try:
        with _open(url, timeout) as resp:
            html = resp.read(2_000_000).decode("utf-8", errors="replace")
    except urllib.error.URLError as e:
        raise ResolveError(f"Couldn't reach {url}: {e}") from e
    parser = _LinkExtractor()
    parser.feed(html)
    return parser.hrefs


_VERSION_DIR_RE = re.compile(r"^\d+(\.\d+)*/?$")
_NAMED_HOP_FALLBACKS = ("release", "workstation", "x86_64", "amd64", "iso", "live", "spins")
_NAMED_HOP_PRIORITY = {name: i for i, name in enumerate(_NAMED_HOP_FALLBACKS)}


_PRERELEASE_RE = re.compile(r"[-_.~](rc|beta|alpha|pre)[-_.]?\d*([-_.]|$)")


def _iso_candidate_score(name: str):
    """Rank matched ISO filenames: prefer amd64/x86_64 over arm64/riscv64/i386,
    full desktop/workstation/live editions over minimal/netinst, and newest
    version via `_natural_key`."""
    low = name.lower()
    if any(tok in low for tok in ("amd64", "x86_64", "x64")):
        arch_rank = 3
    elif any(tok in low for tok in ("riscv64", "arm64", "aarch64", "ppc64", "s390x")):
        arch_rank = 0
    elif any(tok in low for tok in ("i386", "i686", "32bit", "x86.")):
        arch_rank = 1
    else:
        arch_rank = 2

    if any(tok in low for tok in ("minimal", "netinst", "mini.")):
        edition_rank = 0
    elif any(tok in low for tok in ("desktop", "workstation", "live", "full", "standard")):
        edition_rank = 2
    else:
        edition_rank = 1
    return (arch_rank, edition_rank, _natural_key(name))


def _natural_key(name: str):
    """Sort key that compares the numbers in a file name as numbers, so
    'x-3.24.10.iso' sorts after 'x-3.24.9.iso' (plain string order gets that
    backwards)."""
    parts = re.split(r"(\d+)", name.lower())
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts]


def _version_key(name: str):
    return [int(p) for p in name.rstrip("/").split(".") if p.isdigit()]


def _resolve_dirtree(base_url: str, pattern: str, max_hops: int = 3) -> str:
    """
    Walk an Apache/nginx-style directory index. At each hop:
      1. If a filename in the current directory matches `pattern`
         (fnmatch glob, taken straight from distros.json), return it.
      2. Otherwise descend into version-numbered subfolders, highest first
         (e.g. try '26.10/' before '24.04/'), then named fallback folders
         ('release/', 'x86_64/', ...).
    Gives up after max_hops descents down any one path.

    Backtracks across siblings: if the highest-numbered subfolder turns out
    to be a dead end (no match found anywhere below it within the hop
    budget), the next-highest sibling is tried instead, and so on. This
    matters because release servers commonly pre-create a folder for the
    *next* dev cycle (e.g. cdimage.ubuntu.com/kubuntu/releases/26.10/)
    months before it actually ships - it sorts higher than the current
    stable release but only contains empty daily-snapshot scaffolding, not
    a real ISO. Picking the single highest folder and committing to it
    (the original approach) walked straight into that empty folder and
    dead-ended instead of falling back to the real current release.
    """
    url = base_url if base_url.endswith("/") else base_url + "/"
    found = _resolve_dirtree_at(url, pattern, max_hops)
    if found is None:
        raise ResolveError(f"No file matching {pattern!r} found under {base_url} "
                            f"(within {max_hops} hops)")
    return found


def _resolve_dirtree_at(url: str, pattern: str, hops_left: int) -> Optional[str]:
    """One node of the backtracking search used by _resolve_dirtree. Returns
    a direct URL on success, or None if this subtree is a dead end (caller
    tries the next sibling instead of raising)."""
    try:
        hrefs = _fetch_links(url)
    except ResolveError:
        return None

    def _leaf_name(href: str) -> str:
        return urllib.parse.unquote(href.rstrip("/").rsplit("/", 1)[-1])

    pats = [p.strip() for p in pattern.split(";") if p.strip()]
    matches = [
        h for h in hrefs
        if not h.endswith("/") and any(fnmatch.fnmatch(_leaf_name(h), p) for p in pats)
    ]
    if matches:
        # Loose patterns like "ubuntu-*.iso" also match the server ISO
        # sitting in the same directory. Prefer non-server variants
        # unless a server image is literally the only thing that matched.
        non_server = [m for m in matches if "server" not in m.lower()]
        if non_server:
            matches = non_server
        # Release candidates / betas sit next to the real releases in some folders
        # (Alpine's latest-stable keeps 3.24.0_rc1 beside 3.24.4) - skip them when a
        # final release is there too.
        final = [m for m in matches if not _PRERELEASE_RE.search(m.lower())]
        if final:
            matches = final
        best = max(matches, key=lambda h: _iso_candidate_score(_leaf_name(h)))
        return urllib.parse.urljoin(url, best)

    if hops_left <= 0:
        return None

    def _descend(name: str) -> str:
        sub = urllib.parse.urljoin(url, name)
        return sub if sub.endswith("/") else sub + "/"

    version_dirs = sorted(
        (h for h in hrefs if _VERSION_DIR_RE.match(h)),
        key=_version_key, reverse=True,
    )[:3]
    for d in version_dirs:
        result = _resolve_dirtree_at(_descend(d), pattern, hops_left - 1)
        if result is not None:
            return result

    named = sorted(
        (h for h in hrefs if h.rstrip("/").lower() in _NAMED_HOP_PRIORITY),
        key=lambda h: (_NAMED_HOP_PRIORITY[h.rstrip("/").lower()], h.lower()),
    )
    for d in named:
        result = _resolve_dirtree_at(_descend(d), pattern, hops_left - 1)
        if result is not None:
            return result

    return None


def _resolve_sourceforge_latest(url: str) -> str:
    """SourceForge's /files/latest/download 302-redirects to the newest upload."""
    try:
        with _open(url) as resp:
            return resp.geturl()
    except urllib.error.URLError as e:
        raise ResolveError(f"SourceForge latest-download check failed: {e}") from e


def _resolve_single(entry: dict) -> str:
    t = entry.get("type")

    if t == "direct_file":
        return entry["url"]

    if t == "sourceforge_latest":
        return _resolve_sourceforge_latest(entry["url"])

    if t == "dirtree":
        return _resolve_dirtree(entry["base"], entry["pattern"],
                                 entry.get("max_hops", 3))

    raise ResolveError(f"No resolver implemented for type={t!r}")


def resolve_candidates(entry: dict) -> list[dict]:
    """Resolve primary source plus any configured mirror/fallback entries,
    returning provenance metadata dicts in priority order."""
    specs: list[dict] = [entry]
    for fb in (entry.get("mirrors") or entry.get("fallback_urls") or entry.get("fallback") or []):
        if isinstance(fb, str):
            specs.append({"type": "direct_file", "url": fb})
        elif isinstance(fb, dict):
            specs.append(fb)

    results: list[dict] = []
    errors: list[str] = []
    seen_urls: set[str] = set()
    for idx, spec in enumerate(specs):
        try:
            url = _resolve_single(spec)
        except ResolveError as exc:
            errors.append(str(exc))
            continue
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        parsed = urllib.parse.urlsplit(url)
        results.append({
            "url": url,
            "method": spec.get("type", "direct_file"),
            "source_host": (parsed.hostname or "").lower(),
            "mirror_index": idx,
            "sha256": spec.get("sha256") or entry.get("sha256") or "",
            "sha256_url": spec.get("sha256_url") or entry.get("sha256_url") or "",
            "min_bytes": int(spec.get("min_bytes") or entry.get("min_bytes") or 0),
        })

    if not results:
        raise ResolveError("; ".join(errors) if errors else "No usable download candidates resolved")
    return results


def resolve_with_metadata(entry: dict) -> dict:
    """Resolve the primary working URL along with source provenance metadata."""
    return resolve_candidates(entry)[0]


def resolve(entry: dict) -> str:
    """
    entry: one value from iso_sources.json["entries"][distro_name], e.g.
      {"type": "dirtree", "base": "https://cdimage.kali.org/current/",
       "pattern": "kali*live*.iso", "max_hops": 0}

    Returns a direct, currently-live URL ready to stream-download.
    Tries configured fallback mirrors automatically if primary resolution fails.
    Raises ResolveError if nothing usable could be found right now.
    """
    return resolve_candidates(entry)[0]["url"]


def has_download(entry: Optional[dict]) -> bool:
    """Cheap, no-network check for whether to show the Download button at all."""
    return bool(entry) and entry.get("type") in (
        "direct_file", "sourceforge_latest", "dirtree"
    )
