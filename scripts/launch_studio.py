"""Open this workspace's studio, starting one hidden local server if necessary."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen
import webbrowser


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--no-browser",action="store_true")
    parser.add_argument("--port",type=int,default=8765)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    config=root/"config.yaml"
    identity=hashlib.sha256(str(config).casefold().encode("utf-8")).hexdigest()
    directory=root/"local/ui";directory.mkdir(parents=True,exist_ok=True)
    url=f"http://127.0.0.1:{args.port}"

    def ready():
        try:
            with urlopen(url+"/api/state",timeout=2) as response:
                state=json.load(response)
            if state.get("workspace_id")!=identity:
                raise ValueError(f"Port {args.port} belongs to another server. Use --port with a free port.")
            return True
        except URLError:
            return False

    if not ready():
        with (directory/"server.log").open("ab") as output:
            process=subprocess.Popen([sys.executable,"-m","karton_motion","studio","--config",str(config),"--port",str(args.port)],
                cwd=root,stdin=subprocess.DEVNULL,stdout=output,stderr=output,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0,
                env=dict(os.environ,PYTHONUTF8="1"))
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            if ready():break
            if process.poll() is not None:
                raise RuntimeError(f"Studio could not start. See {directory/'server.log'}")
            time.sleep(.3)
        else:
            raise RuntimeError(f"Startup is taking longer than expected. See {directory/'server.log'}")
    if not args.no_browser:webbrowser.open(url)
    print(url)
    return 0


if __name__=="__main__":
    try:raise SystemExit(main())
    except (ValueError,RuntimeError,OSError) as error:
        print(str(error),file=sys.stderr)
        raise SystemExit(1)
