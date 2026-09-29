from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from .config import load_config
from .util import atomic_json, log, Timer


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="karton", description="Локальная монтажная студия")
    sub = parser.add_subparsers(dest="command", required=True)
    from .jobs.cli import arguments as job_arguments
    job_arguments(sub)
    studio = sub.add_parser("studio", help="Открыть локальный интерфейс монтажа")
    studio.add_argument("--config", type=Path, default=Path("config.yaml"))
    studio.add_argument("--port", type=int, default=8765)
    studio.add_argument("--open", action="store_true")
    doctor = sub.add_parser("doctor")
    doctor.add_argument("--report", type=Path, default=Path("local/doctor.json"))
    probe = sub.add_parser("probe")
    probe.add_argument("source", type=Path)
    probe.add_argument("--report", type=Path, default=Path("local/probe.json"))
    for command in ("validate", "analyze", "plan", "privacy-plan", "motion-preview", "render", "qa"):
        p = sub.add_parser(command)
        p.add_argument("--config", type=Path, default=Path("config.yaml"))
        if command in ("validate", "render"):
            p.add_argument("--production", action="store_true")
        if command == "motion-preview":
            p.add_argument("--at", type=float, default=30)
            p.add_argument("--template", choices=("card","editorial","action"))
            p.add_argument("--telegram", action="store_true", help="Вариант оффера о мини-приложении")
        if command in ("render", "qa"):
            p.add_argument("--reel", type=int, default=1)
            p.add_argument("--telegram", action="store_true")
    args = parser.parse_args(argv)
    try:
        with Timer() as timer:
            if args.command == "studio":
                from .ui.server import serve
                serve(args.config,args.port,args.open)
                return 0
            elif args.command == "doctor":
                from .qa.doctor import doctor
                result = doctor(Path.cwd())
                atomic_json(args.report, result)
                print(json.dumps(result, ensure_ascii=False, indent=2))
            elif args.command == "probe":
                from .ingest.probe import probe
                result = probe(args.source.resolve())
                atomic_json(args.report, result)
                print(json.dumps(result, ensure_ascii=False, indent=2))
            elif args.command in ("jobs", "run"):
                from .jobs.cli import execute as execute_job
                result = execute_job(args)
                running = args.command=="run" or getattr(args,"action",None)=="worker" or (getattr(args,"action",None)=="resume" and args.run)
                states=[result.get("state")] if isinstance(result,dict) else [item.get("state") for item in result]
                if running and any(state in ("failed","cancelled") for state in states):
                    return 2
            else:
                config = load_config(args.config)
                if getattr(args, "production", False):
                    errors = config.publication_errors()
                    if errors:
                        for error in errors:
                            log("publication", "blocked", reason=error)
                        return 2
                if args.command == "validate":
                    result = {"valid": True, "production": getattr(args, "production", False)}
                else:
                    from .pipeline import execute
                    result = execute(args.command, config, args)
        log(args.command, "complete", elapsed_sec=timer.seconds)
        return 0
    except (ValueError, RuntimeError, OSError) as exc:
        # Pydantic can echo user data. Report structured locations without values.
        from pydantic import ValidationError
        if isinstance(exc, ValidationError):
            reason = [{"field": ".".join(map(str,e["loc"])), "error": e["type"]} for e in exc.errors()]
        else:
            reason = str(exc)
        log(args.command, "error", reason=reason)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
