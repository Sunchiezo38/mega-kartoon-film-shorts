from __future__ import annotations

import json
from pathlib import Path
from ..config import load_config
from .store import QueueStore, TERMINAL
from .worker import submit, run_once, run_worker


def arguments(sub):
    run = sub.add_parser("run", help="Получить ролик одним заданием с контрольными точками")
    run.add_argument("--config", type=Path, default=Path("config.yaml"))
    run.add_argument("--new", action="store_true", help="Создать отдельное задание вместо повторного использования")
    jobs = sub.add_parser("jobs", help="Локальная очередь заданий")
    commands = jobs.add_subparsers(dest="action", required=True)
    add = commands.add_parser("add")
    add.add_argument("--config", type=Path, default=Path("config.yaml"))
    add.add_argument("--new", action="store_true")
    for action in ("list", "show", "cancel", "resume", "worker"):
        parser = commands.add_parser(action)
        parser.add_argument("--database", type=Path, default=Path("local/jobs/queue.sqlite3"))
        if action in ("show", "cancel", "resume"):
            parser.add_argument("job_id")
        if action == "resume":
            parser.add_argument("--run", action="store_true")
        if action == "worker":
            parser.add_argument("--watch", action="store_true")


def summary(store, row):
    config = json.loads(row["config_json"])
    result = json.loads(row["result_json"]) if row["result_json"] else None
    return {"job_id": row["id"], "state": row["state"], "stage": row["stage"],
            "progress": row["progress"], "attempt": row["attempt"],
            "database": str(store.database), "workspace": config["work_dir"],
            "index": str(Path(config["work_dir"])/result["index"]) if result else None,
            "error_code": row["error_code"], "error_message": row["error_message"],
            "publication_state": row["publication_state"]}


def execute(args):
    if args.command == "run" or args.action == "add":
        store, row = submit(load_config(args.config), force=args.new)
        if args.command == "run":
            if row["state"] in TERMINAL:
                row = store.resume(row["id"])
            row = run_once(store, row["id"]) or store.get(row["id"])
        result = summary(store, row)
    else:
        store = QueueStore(args.database)
        if args.action == "list":
            result = store.list()
        elif args.action == "show":
            result = summary(store, store.get(args.job_id))
            result["events"] = store.events(args.job_id)
        elif args.action == "cancel":
            result = summary(store, store.cancel(args.job_id))
        elif args.action == "resume":
            row = store.resume(args.job_id)
            if args.run:
                row = run_once(store, row["id"]) or store.get(row["id"])
            result = summary(store, row)
        elif args.action == "worker":
            result = run_worker(store, watch=args.watch)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result
