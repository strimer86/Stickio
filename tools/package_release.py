"""Validate and pack a Stickio site release without server configuration."""
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
DIST = ROOT / "dist"


def package():
    version = json.loads((SITE / "version.json").read_text(encoding="utf-8"))["version"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",version):
        raise ValueError("Invalid version")
    installer = DIST / f"Stickio_Setup_{version}.exe"
    digest = hashlib.sha256(installer.read_bytes()).hexdigest()
    files = ["index.html","privacy.html","en/index.html","en/privacy.html"]
    for locale in ("","en/"):
        page = (SITE / (locale+"index.html")).read_text(encoding="utf-8")
        if digest not in re.sub(r"<wbr\s*/?>","",page) or "/downloads/"+installer.name not in page:
            raise ValueError("Incorrect checksum or download link: "+locale)
        if not re.search(r'"softwareVersion"\s*:\s*"'+re.escape(version)+'"',page):
            raise ValueError("Inconsistent version: "+locale)
    files.extend(f"assets/screenshot-{name}.{ext}" for name in ("note","settings","search")
                 for ext in ("png","webp"))
    result = DIST / f"Stickio_site_{version}.zip"
    with ZipFile(result,"w",compression=ZIP_DEFLATED) as archive:
        archive.write(installer,"downloads/"+installer.name)
        for f in files+["version.json"]:
            archive.write(SITE/f,f)
    with ZipFile(result) as archive:
        if archive.testzip() or hashlib.sha256(archive.read("downloads/"+installer.name)).hexdigest()!=digest:
            raise ValueError("Corrupt archive")
    print(result.name,digest)


if __name__=="__main__":
    package()

