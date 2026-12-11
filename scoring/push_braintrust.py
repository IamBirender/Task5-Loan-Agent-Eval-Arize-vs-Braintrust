"""Push the Braintrust scorers with zip paths Linux can import.

Braintrust's push command writes Windows paths with backslashes into the bundle.
The hosted runtime then fails with "No module named scoring.braintrust_scorers".

This file lives under scoring/, so running it as a script puts that folder first
on sys.path and `import platform` loads scoring/platform.py instead of the stdlib.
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
sys.path[:] = [path for path in sys.path if os.path.abspath(path or os.getcwd()) != _SCORING]
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.chdir(ROOT)
load_dotenv(os.path.join(ROOT, ".env"))

_relpath = os.path.relpath
_write = zipfile.ZipFile.write


def _posix_relpath(*args, **kwargs):
    return _relpath(*args, **kwargs).replace("\\", "/")


def _write_posix(self, filename, arcname=None, compress_type=None, compresslevel=None):
    if isinstance(arcname, str):
        arcname = arcname.replace("\\", "/")
    return _write(self, filename, arcname, compress_type=compress_type, compresslevel=compresslevel)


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

from braintrust.cli.__main__ import main  # after sys.path fix so stdlib platform wins

if __name__ == "__main__":
    _preflight()
    sys.argv = [sys.argv[0], "push", "scoring/braintrust_scorers.py", "--if-exists", "replace"]
    main()
