"""Download Blender's openly licensed film for a local, non-advertising demo.

No inference service is called. The soundtrack album has a different license;
this downloader only obtains the film and its supplied subtitles.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
import urllib.request
import zipfile

BASE = "https://download.blender.org/demo/movies/ToS/"


def download(url: str, destination: Path) -> None:
    if destination.is_file():
        print(f"Using existing {destination.name}", flush=True)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "KartonMotionStudio/0.2 (local demo)"})
    start = time.perf_counter()
    with urllib.request.urlopen(request, timeout=90) as response, partial.open("wb") as stream:
        expected = int(response.headers.get("Content-Length", 0))
        copied = 0
        last_report = start
        while block := response.read(4 * 1024 * 1024):
            stream.write(block)
            copied += len(block)
            now = time.perf_counter()
            if now - last_report >= 15:
                print(json.dumps({"download": destination.name, "bytes": copied, "total": expected}), flush=True)
                last_report = now
        stream.flush()
        os.fsync(stream.fileno())
    if expected and copied != expected:
        raise RuntimeError("Incomplete download; the partial file was not accepted")
    partial.replace(destination)
    print(json.dumps({"download": destination.name, "bytes": copied, "seconds": round(time.perf_counter()-start, 2)}), flush=True)


def sha256(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, default=Path("data/demo/tears-of-steel"))
    args = parser.parse_args()
    root = args.directory.resolve()
    root.mkdir(parents=True, exist_ok=True)
    archive = root / "tears_of_steel_1080p.mov.zip"
    video = root / "tears_of_steel_1080p.mov"
    if not video.is_file():
        download(BASE + archive.name, archive)
        with zipfile.ZipFile(archive) as bundle:
            media = [item for item in bundle.infolist() if Path(item.filename).suffix.lower() == ".mov"]
            if len(media) != 1 or media[0].file_size > 4 * 1024**3:
                raise ValueError("Unexpected demo archive contents")
            partial = video.with_suffix(".mov.part")
            # A fixed destination prevents archive paths escaping the demo directory.
            with bundle.open(media[0]) as source, partial.open("wb") as target:
                shutil.copyfileobj(source, target, length=4 * 1024 * 1024)
            partial.replace(video)
    files = {"video": {"path": video.name, "sha256": sha256(video)}}
    for language in ("en", "ru"):
        subtitle = root / f"TOS-{language}.srt"
        download(BASE + "subtitles/" + subtitle.name, subtitle)
        files[language] = {"path": subtitle.name, "sha256": sha256(subtitle)}
    manifest = {
        "schema_version": 1,
        "title": "Tears of Steel",
        "creator": "Blender Foundation / Blender Institute; director Ian Hubert",
        "source_url": BASE + archive.name,
        "license": "CC-BY-3.0",
        "license_url": "https://creativecommons.org/licenses/by/3.0/",
        "evidence_url": "https://mango.blender.org/about/",
        "checked_on": "2026-09-29",
        "use": "local technical demonstration; no advertising endorsement; no public upload",
        "attribution": "Tears of Steel © Blender Foundation | mango.blender.org | CC BY 3.0. Edited excerpt: framing, subtitles and audio leveling.",
        "restrictions": [
            "Retain attribution, title, license notice and indication of changes in exports.",
            "Actors' portrait/privacy rights remain; do not imply endorsement or use actors in advertising.",
            "Standalone soundtrack files are CC BY-ND 3.0 and are not downloaded or used separately.",
            "Supplied translations are for local evaluation; separately verify translator attribution before distribution.",
        ],
        "files": files,
    }
    (root / "provenance.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ready": str(video), "sha256": files["video"]["sha256"]}), flush=True)


if __name__ == "__main__":
    main()
