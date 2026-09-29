import hashlib
import json
from pathlib import Path
from ..util import atomic_json, read_json, digest


class Cache:
    def __init__(self, root: Path):
        self.root = root

    def key(self, stage: str, source_hash: str, settings: dict, version: str) -> str:
        payload = json.dumps([stage, source_hash, settings, version], sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, stage: str, key: str):
        path = self.root / stage / key
        try:
            manifest = read_json(path / "manifest.json")
            if manifest["status"] != "complete" or manifest["key"] != key:
                return None
            if digest(path / "result.json") != manifest["sha256"]:
                return None
            return read_json(path / "result.json")
        except (OSError, KeyError, ValueError):
            return None

    def put(self, stage: str, key: str, value):
        path = self.root / stage / key
        atomic_json(path / "result.json", value)
        atomic_json(path / "manifest.json", {"status": "complete", "key": key, "sha256": digest(path / "result.json")})
