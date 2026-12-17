"""Known security holes of the installed packages, from osv.dev. (plan, problem 18)

Sends only the names and versions of public packages.

    python docs/audit/known_holes.py
"""
import importlib.metadata as installed
import json
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INDIRECT = ("starlette", "pydantic", "anyio", "h11", "idna", "certifi", "jinja2", "pillow", "fonttools", "setuptools")


def ask(address: str, body=None) -> dict:
    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request(f"https://api.osv.dev/v1/{address}", data, {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(request, timeout=60))


packages = {("PyPI", *line.split("==")) for line in (ROOT / "requirements.txt").read_text().split()}
for name in INDIRECT:
    try:
        packages.add(("PyPI", name, installed.version(name)))
    except installed.PackageNotFoundError:
        pass
for part in ("backend", "broker"):
    lock = json.loads((ROOT / part / "package-lock.json").read_text())
    packages |= {("npm", path.split("node_modules/")[-1], info["version"]) for path, info in lock["packages"].items() if path}
packages = sorted(packages)

answer = ask("querybatch", {"queries": [{"package": {"ecosystem": kind, "name": name}, "version": version}
                                        for kind, name, version in packages]})
print(f"{len(packages)} packages checked")
for (kind, name, version), result in zip(packages, answer["results"]):
    holes = [hole["id"] for hole in result.get("vulns", []) if hole["id"].startswith("GHSA")]
    if holes:
        levels = Counter(ask(f"vulns/{hole}").get("database_specific", {}).get("severity", "unknown") for hole in holes)
        print(f"  {kind} {name} {version}: " + ", ".join(f"{count} {level.lower()}" for level, count in levels.most_common()))
