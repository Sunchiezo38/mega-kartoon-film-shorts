"""Measured process-tree RAM and per-device GPU memory, with explicit scope."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import psutil
from .util import atomic_json


class ResourceMonitor:
    def __init__(self, *, stage: str, job_id: str = "interactive", report: Path | None = None):
        self.stage = stage
        self.job_id = os.environ.get("KARTON_JOB_ID", job_id)
        self.report_path = report
        self.stop = threading.Event()
        self.peak_rss = 0
        self.gpus = {}
        self.samples = 0

    def _sample(self, gpu=False):
        try:
            process = psutil.Process(os.getpid())
            processes = [process, *process.children(recursive=True)]
            memory = 0
            for child in processes:
                try:
                    memory += child.memory_info().rss
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            self.peak_rss = max(self.peak_rss, memory)
            self.samples += 1
        except psutil.Error:
            pass
        if gpu and shutil.which("nvidia-smi"):
            try:
                result = subprocess.run(["nvidia-smi", "--query-gpu=index,name,memory.used", "--format=csv,noheader,nounits"],
                                        capture_output=True, text=True, timeout=4,
                                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                for line in result.stdout.splitlines():
                    index, name, used = [part.strip() for part in line.split(",")]
                    used = int(used)
                    item = self.gpus.setdefault(index, {"name": name, "baseline_mib": used, "peak_device_mib": used})
                    item["peak_device_mib"] = max(item["peak_device_mib"], used)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass

    def _loop(self):
        last_gpu = 0
        while not self.stop.wait(0.2):
            now = time.perf_counter()
            gpu = now-last_gpu > 2
            self._sample(gpu=gpu)
            if gpu:
                last_gpu = now

    def __enter__(self):
        self.start = time.perf_counter()
        self._sample(gpu=True)
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, kind, error, traceback):
        self.stop.set()
        self.thread.join(timeout=6)
        self._sample(gpu=True)
        self.result = {
            "job_id": self.job_id, "stage": self.stage,
            "status": "failed" if error else "complete",
            "elapsed_sec": round(time.perf_counter()-self.start, 3),
            "peak_process_tree_rss_mib": round(self.peak_rss/1024**2, 2),
            "ram_sampling_interval_ms": 200, "samples": self.samples,
            "gpus": self.gpus,
            "gpu_scope": "whole device, includes other applications; not per-job allocation",
            "gpu_sampling_interval_sec": 2,
        }
        if self.report_path:
            atomic_json(self.report_path, self.result)


def measure(stage, function, *args, **kwargs):
    with ResourceMonitor(stage=stage) as monitor:
        result = function(*args, **kwargs)
    return result, monitor.result
