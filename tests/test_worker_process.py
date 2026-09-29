import json
import os
import subprocess
import sys
import time
import psutil
from karton_motion.jobs.process import ProcessGroup
from karton_motion.jobs.store import alive


def test_closing_owned_process_group_terminates_native_descendants(tmp_path):
    gate=tmp_path/"go"
    ready=tmp_path/"ready.json"
    code="""
import json,subprocess,sys,time
from pathlib import Path
import psutil
gate,ready=map(Path,sys.argv[1:])
while not gate.exists(): time.sleep(.01)
child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])
ready.write_text(json.dumps({'pid':child.pid,'created':psutil.Process(child.pid).create_time()}))
time.sleep(30)
"""
    process=subprocess.Popen([sys.executable,"-c",code,str(gate),str(ready)],
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
    group=None
    try:
        group=ProcessGroup(process,2)
        gate.write_text("start")
        deadline=time.monotonic()+5
        while not ready.exists() and time.monotonic()<deadline:
            time.sleep(.02)
        assert ready.is_file()
        child=json.loads(ready.read_text())
        assert alive(child["pid"],child["created"])
        group.close()
        deadline=time.monotonic()+3
        while alive(child["pid"],child["created"]) and time.monotonic()<deadline:
            time.sleep(.02)
        assert not alive(child["pid"],child["created"])
        assert process.poll() is not None
    finally:
        if group is not None:
            group.close()
        elif process.poll() is None:
            process.kill();process.wait(timeout=5)
