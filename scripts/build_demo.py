"""Build the browser demo into a folder that any static host can serve.

    make demo                            build it and open it at http://localhost:8000
    python3 scripts/build_demo.py site   build only

Packs the current agent code next to Pyodide, which is Python compiled for the browser. Pyodide is
downloaded from npm at a pinned version, checked against a pinned hash, and served from the same
place as the page, so a visitor's browser contacts no other site.
"""
import base64
import functools
import hashlib
import http.server
import io
import shutil
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ("index.html", "style.css", "app.js", "worker.js")
VERSION = "314.0.8"
URL = f"https://registry.npmjs.org/pyodide/-/pyodide-{VERSION}.tgz"
SHA512 = "74Wq1kXOC+CCEzAfxuRAO701nAcCMLjf8NrwvWpu8S41dVMXwXmLQ05dYB+F4e46AdnGo0oq7YHSVUpHsoarLQ=="      # from npm
RUNTIME = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")


def verified(data: bytes) -> bytes:
    if base64.b64encode(hashlib.sha512(data).digest()).decode() != SHA512:
        raise SystemExit(f"Pyodide {VERSION} does not match its pinned hash. Nothing was built.")
    return data


def pack_agent(target: Path):
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted((ROOT / "src/calloff_agent").glob("*.py")):
            z.write(path, f"calloff_agent/{path.name}")
        z.write(ROOT / "demo/session.py", "session.py")


def build(out: Path):
    with urllib.request.urlopen(URL, timeout=120) as r:
        archive = verified(r.read())
    (out / "pyodide").mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for name in RUNTIME:
            (out / "pyodide" / name).write_bytes(tar.extractfile(f"package/{name}").read())
    for name in PAGE:
        shutil.copy(ROOT / "demo" / name, out / name)
    pack_agent(out / "agent.zip")


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      ".mjs": "text/javascript", ".js": "text/javascript", ".wasm": "application/wasm"}


def main(argv):
    serve = "--serve" in argv
    out = Path(next((a for a in argv if not a.startswith("-")), ROOT / "site"))
    build(out)
    print(f"Built {out}")
    if serve:
        print("Open http://localhost:8000 (Ctrl+C to stop)")
        try:
            http.server.ThreadingHTTPServer(("127.0.0.1", 8000), functools.partial(Handler, directory=str(out))).serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main(sys.argv[1:])
