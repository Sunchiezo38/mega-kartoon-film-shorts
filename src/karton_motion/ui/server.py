"""Loopback-only UI server. All expensive work goes through the existing queue."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
from urllib.parse import urlsplit, parse_qs, unquote

from ..jobs.process import ProcessGroup
from ..privacy.text import redact
from ..util import atomic_json
from .service import Studio

STATIC = Path(__file__).parent/"static"
FILES = {"video.mp4", "cover.jpg", "timeline.json", "captions.srt", "storyboard.md", "qa_report.json", "privacy.json",
         "hooks.json", "render_report.json", "ATTRIBUTION.txt", "index.html"}


class Handler(BaseHTTPRequestHandler):
    server_version = "MotionStudio/0.3"

    def log_message(self, *_):
        pass

    def headers_common(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")

    def valid_host(self):
        return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}

    def json_response(self, value, status=200):
        body=json.dumps(value,ensure_ascii=False,allow_nan=False).encode("utf-8")
        self.send_response(status);self.headers_common()
        self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(body)));self.send_header("Cache-Control","no-store");self.end_headers()
        if self.command!="HEAD":self.wfile.write(body)

    def file_response(self, path, mime=None):
        size=path.stat().st_size;start=0;end=size-1;status=200
        requested=self.headers.get("Range")
        if requested:
            match=re.fullmatch(r"bytes=(\d*)-(\d*)",requested)
            if not match or not any(match.groups()):
                self.send_error(416);return
            a,b=match.groups()
            if a:
                start=int(a);end=min(size-1,int(b)) if b else size-1
            else:start=max(0,size-int(b))
            if start>=size or end<start:
                self.send_response(416);self.send_header("Content-Range",f"bytes */{size}");self.end_headers();return
            status=206
        self.send_response(status);self.headers_common()
        self.send_header("Content-Type",mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Accept-Ranges","bytes");self.send_header("Content-Length",str(end-start+1))
        self.send_header("Cache-Control","no-cache")
        if status==206:self.send_header("Content-Range",f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command=="HEAD":return
        with path.open("rb") as stream:
            stream.seek(start);remaining=end-start+1
            while remaining:
                chunk=stream.read(min(256*1024,remaining))
                if not chunk:break
                self.wfile.write(chunk);remaining-=len(chunk)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            if not self.valid_host():self.json_response({"error":"Invalid host"},403);return
            route=urlsplit(self.path);path=route.path;query=parse_qs(route.query)
            studio=self.server.studio
            if path in ("/","/app.js","/app.css"):
                target=STATIC/("index.html" if path=="/" else path[1:]);self.file_response(target);return
            if path=="/api/state":self.json_response({**studio.state(),"csrf":self.server.csrf});return
            match=re.fullmatch(r"/api/jobs/([a-f0-9]{20})",path)
            if match:self.json_response(studio.detail(match[1],int(query.get("reel",[1])[0])));return
            match=re.fullmatch(r"/media/([a-f0-9]{20})/(\d+)/([^/]+)",path)
            if match and match[3] in FILES:
                folder,_=studio.result_folder(match[1],int(match[2]))
                target=folder/match[3]
                if target.is_file():self.file_response(target);return
            self.json_response({"error":"Не найдено"},404)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
            pass
        except (ValueError,OSError,KeyError) as error:
            self.json_response({"error":redact(str(error))[:300]},400)

    def do_POST(self):
        try:
            origin=self.headers.get("Origin","")
            expected="http://"+self.headers.get("Host","")
            if not self.valid_host() or origin!=expected or not secrets.compare_digest(self.headers.get("X-Studio-CSRF",""),self.server.csrf):
                self.json_response({"error":"Запрос не из локального интерфейса"},403);return
            size=int(self.headers.get("Content-Length","0"))
            path=urlsplit(self.path).path;studio=self.server.studio
            if path=="/api/upload":
                self.upload(size);return
            if not 0<size<=2*1024*1024:
                self.json_response({"error":"Неверный размер запроса"},413);return
            data=json.loads(self.rfile.read(size))
            if path=="/api/jobs":self.json_response(studio.create_job(data),201);return
            if path=="/api/import":self.json_response(studio.register(Path(data["path"])),201);return
            match=re.fullmatch(r"/api/jobs/([a-f0-9]{20})/(cancel|resume|revise|preview|review)",path)
            if match:
                job,action=match.groups();reel=int(data.get("reel",1))
                if action=="cancel":studio.store.cancel(job);self.json_response({"state":"cancel_requested"});return
                if action=="resume":studio.store.resume(job);self.json_response({"state":"queued"});return
                if action=="revise":self.json_response(studio.revise(job,reel,data["edits"]),201);return
                if action=="review":self.json_response(studio.confirm_review(job,reel,data));return
                if action=="preview":
                    image=studio.preview(job,reel,data)
                    self.send_response(200);self.headers_common();self.send_header("Content-Type","image/jpeg")
                    self.send_header("Content-Length",str(len(image)));self.send_header("Cache-Control","no-store");self.end_headers();self.wfile.write(image);return
            self.json_response({"error":"Не найдено"},404)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass
        except Exception as error:
            from pydantic import ValidationError
            message="Проверьте поля: "+", ".join(".".join(map(str,item["loc"])) for item in error.errors()) if isinstance(error,ValidationError) else redact(str(error))[:300]
            self.json_response({"error":message},400)

    def upload(self,size):
        studio=self.server.studio
        directory=studio.root/"data/imports";directory.mkdir(parents=True,exist_ok=True)
        if not 0<size<=50*1024**3 or shutil.disk_usage(directory).free<size+1024**3:
            self.json_response({"error":"Файл слишком большой или недостаточно места"},413);return
        name=Path(unquote(self.headers.get("X-Filename","video.mp4"))).name
        suffix=Path(name).suffix.lower()
        if suffix not in (".mp4",".mov",".mkv",".webm",".avi",".m4v",".mts",".m2ts",".ts",".mxf"):
            self.json_response({"error":"Нужен видеофайл"},400);return
        target=directory/(secrets.token_hex(16)+suffix)
        partial=target.with_suffix(".part")
        try:
            with partial.open("xb") as stream:
                remaining=size
                while remaining:
                    chunk=self.rfile.read(min(1024*1024,remaining))
                    if not chunk:raise ValueError("Импорт прерван")
                    stream.write(chunk);remaining-=len(chunk)
                stream.flush();os.fsync(stream.fileno())
            os.replace(partial,target)
            result=studio.register(target,display_name=name)
            self.json_response(result,201)
        except Exception:
            partial.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            raise


class Server(ThreadingHTTPServer):
    daemon_threads=True

    def __init__(self,address,studio):
        super().__init__(address,Handler)
        self.studio=studio;self.csrf=secrets.token_urlsafe(32)


def serve(config_path,port=8765,open_browser=False):
    if not config_path.is_file():
        import yaml
        from ..config import Config
        config_path.parent.mkdir(parents=True,exist_ok=True)
        with config_path.open("x",encoding="utf-8") as stream:
            yaml.safe_dump(Config(source=Path("data/input.mp4")).model_dump(mode="json"),stream,allow_unicode=True,sort_keys=False)
    studio=Studio(config_path)
    server=Server(("127.0.0.1",port),studio)
    url=f"http://127.0.0.1:{server.server_port}"
    process=subprocess.Popen([sys.executable,"-m","karton_motion","jobs","worker","--watch","--database",str(studio.store.database)],
                             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
    group=ProcessGroup(process,studio.config.resources.ram_limit_gb)
    atomic_json(studio.directory/"server.json",{"url":url,"pid":os.getpid(),"local_only":True})
    print(json.dumps({"studio":url,"local_only":True},ensure_ascii=False),flush=True)
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:server.serve_forever(poll_interval=.25)
    except KeyboardInterrupt:pass
    finally:server.server_close();group.close()
