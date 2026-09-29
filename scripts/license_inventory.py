"""Record installed dependency versions and license evidence without copying binaries."""
from importlib import metadata
from pathlib import Path
from karton_motion.util import atomic_json,digest

entries=[]
for distribution in sorted(metadata.distributions(),key=lambda item:item.metadata.get("Name","").lower()):
    name=distribution.metadata.get("Name","")
    if name.lower() in ("pip","setuptools","karton-motion-studio"):
        continue
    evidence=[]
    for file in distribution.files or []:
        if file.name.lower().startswith(("license","copying","notice")):
            path=Path(distribution.locate_file(file))
            if path.is_file():
                evidence.append({"name":str(file).replace("\\","/"),"sha256":digest(path)})
    expression=distribution.metadata.get("License-Expression")
    declared=distribution.metadata.get("License","").strip().splitlines()
    classifiers=[value for value in distribution.metadata.get_all("Classifier",[]) if value.startswith("License ::")]
    urls=distribution.metadata.get_all("Project-URL",[])
    homepage=distribution.metadata.get("Home-page")
    entries.append({"name":name,"version":distribution.version,"license_expression":expression,
                    "declared_license_summary":declared[0][:250] if declared else None,"license_classifiers":classifiers,
                    "sources":urls or ([homepage] if homepage else []),"license_files":evidence,
                    "distribution":"Installed by setup; third-party binaries are not shipped in this repository",
                    "commercial_review":"Metadata and local license-file evidence recorded; packaged distribution requires component and bundled-library review"})
atomic_json(Path(__file__).resolve().parents[1]/"docs/dependency-inventory.json",{
    "schema_version":1,"checked_on":"2026-09-29","scope":"Current core Python environment; optional music worker excluded",
    "status":"Inventory, not a blanket legal approval for redistribution","dependencies":entries})
print(f"Recorded {len(entries)} dependency versions with local license-file hashes")
