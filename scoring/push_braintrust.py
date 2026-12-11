"""Push the Braintrust scorers with zip paths Linux can import.

Braintrust's push command writes Windows paths with backslashes into the bundle.
The hosted runtime then fails with "No module named scoring".

This file lives under scoring/, so running it as a script puts that folder first
on sys.path and `import platform` loads scoring/platform.py instead of the stdlib.
Running it as `python -m scoring.push_braintrust` already imported `scoring`, so
the CLI importer skips scoring/__init__.py and the hosted zip has no scoring package.
"""
import json
import os
import sys
import urllib.error
import urllib.request
import zipfile

from dotenv import load_dotenv

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCORING = os.path.dirname(os.path.abspath(__file__))


def _clean_sys_path() -> None:
    """Put the repo root first. Drop this folder, cwd aliases, and duplicates.

    An empty sys.path entry makes Braintrust's importer treat every local module
    as living under another path, so it never copies scoring/*.py into the zip.
    """
    cleaned = []
    seen = {os.path.normcase(os.path.abspath(_SCORING))}
    root_key = os.path.normcase(os.path.abspath(ROOT))
    seen.add(root_key)
    for path in sys.path:
        if path in ("", "."):
            continue
        key = os.path.normcase(os.path.abspath(path))
        if key in seen or root_key.startswith(key + os.sep):
            continue
        seen.add(key)
        cleaned.append(path)
    sys.path[:] = [ROOT] + cleaned
    os.chdir(ROOT)


def _unload_scoring() -> None:
    """Forget a pre-imported scoring package so the CLI records its source files."""
    for key in [name for name in sys.modules if name == "scoring" or name.startswith("scoring.")]:
        if key == "scoring.push_braintrust":
            continue
        del sys.modules[key]


_clean_sys_path()
load_dotenv(os.path.join(ROOT, ".env"))

_relpath = os.path.relpath
_write = zipfile.ZipFile.write


def _posix_relpath(*args, **kwargs):
    return _relpath(*args, **kwargs).replace("\\", "/")


def _write_posix(self, filename, arcname=None, compress_type=None, compresslevel=None):
    if isinstance(arcname, str):
        arcname = arcname.replace("\\", "/")
    return _write(self, filename, arcname, compress_type=compress_type, compresslevel=compresslevel)


_SCORER_FILES = (
    "scoring/__init__.py",
    "scoring/braintrust_scorers.py",
    "scoring/judge_text.py",
    "scoring/platform.py",
    "scoring/rules.py",
)


def _required_sources() -> list[str]:
    files = []
    for rel in _SCORER_FILES:
        path = os.path.join(ROOT, *rel.split("/"))
        if not os.path.isfile(path):
            raise SystemExit(f"missing {rel} for the Braintrust bundle")
        files.append(path)
    return files


def _package_inits(sources: list[str]) -> list[str]:
    extra = _required_sources()
    seen = {os.path.abspath(path) for path in sources + extra}
    for source in sources + extra:
        try:
            rel = os.path.relpath(os.path.abspath(source), ROOT)
        except ValueError:
            continue
        parts = rel.replace("\\", "/").split("/")
        for i in range(1, len(parts)):
            init = os.path.join(ROOT, *parts[:i], "__init__.py")
            key = os.path.abspath(init)
            if os.path.isfile(init) and key not in seen:
                extra.append(init)
                seen.add(key)
    return extra


def _preflight() -> None:
    key = os.getenv("BRAINTRUST_API_KEY") or ""
    if not key:
        raise SystemExit("Add BRAINTRUST_API_KEY to .env in this folder, with no spaces around =.")
    app = os.getenv("BRAINTRUST_APP_URL", "https://www.braintrust.dev").rstrip("/")
    request = urllib.request.Request(
        app + "/api/apikey/login",
        data=b"{}",
        method="POST",
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        if e.code == 401 or "invalid api key" in raw.lower():
            raise SystemExit(
                "Braintrust rejected BRAINTRUST_API_KEY. Create a new key at "
                "braintrust.dev -> Settings -> API keys and put it in .env."
            ) from e
        raise SystemExit(f"Braintrust login failed ({e.code}): {raw[:1000]}") from e
    orgs = body.get("org_info") if isinstance(body, dict) else None
    if not orgs:
        raise SystemExit("Braintrust login returned no organizations for this API key.")
    names = [org.get("name") for org in orgs if isinstance(org, dict) and org.get("name")]
    print("Braintrust login ok. org=" + ", ".join(names))


os.path.relpath = _posix_relpath
zipfile.ZipFile.write = _write_posix

from braintrust.cli import push as _push  # after sys.path fix so stdlib platform wins
from braintrust.cli.__main__ import main

_orig_upload = _push._upload_bundle


def _upload_bundle(entry_module_name: str, sources: list[str], requirements: str | None) -> str:
    bundled = list(dict.fromkeys(sources + _package_inits(sources)))
    print("Braintrust bundle sources:")
    for source in bundled:
        print(" ", os.path.relpath(source, ROOT).replace("\\", "/"))
    if not any(os.path.relpath(source, ROOT).replace("\\", "/") == "scoring/__init__.py" for source in bundled):
        raise SystemExit("Braintrust bundle is missing scoring/__init__.py; hosted import would fail.")
    return _orig_upload(entry_module_name, bundled, requirements)


_push._upload_bundle = _upload_bundle

if __name__ == "__main__":
    _preflight()
    _unload_scoring()
    sys.argv = [sys.argv[0], "push", "scoring/braintrust_scorers.py", "--if-exists", "replace"]
    main()
