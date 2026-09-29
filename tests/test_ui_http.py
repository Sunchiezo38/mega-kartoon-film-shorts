from http.client import HTTPConnection
import json
from pathlib import Path
import threading
from karton_motion.ui.server import Server


class FixtureStudio:
    def __init__(self,folder):self.folder=folder
    def state(self):return {"sources":[],"jobs":[],"synthetic":True}
    def result_folder(self,*_):return self.folder,None


def test_loopback_host_csrf_and_video_byte_ranges(tmp_path):
    (tmp_path/"video.mp4").write_bytes(bytes(range(256)))
    server=Server(("127.0.0.1",0),FixtureStudio(tmp_path))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    port=server.server_port
    def call(method,path,body=None,headers=None):
        connection=HTTPConnection("127.0.0.1",port,timeout=5)
        connection.request(method,path,body=body,headers=headers or {})
        response=connection.getresponse();data=response.read();result=(response.status,dict(response.getheaders()),data);connection.close();return result
    try:
        assert call("GET","/api/state")[0]==200
        assert call("GET","/api/state",headers={"Host":"evil.example"})[0]==403
        assert call("POST","/api/jobs",body="{}",headers={"Origin":f"http://127.0.0.1:{port}"})[0]==403
        assert call("POST","/api/jobs",body="{}",headers={"Origin":"https://evil.example","X-Studio-CSRF":server.csrf})[0]==403
        status,headers,data=call("GET","/media/"+"a"*20+"/1/video.mp4",headers={"Range":"bytes=10-19"})
        assert status==206 and data==bytes(range(10,20)) and headers["Content-Range"]=="bytes 10-19/256"
        assert call("GET","/media/"+"a"*20+"/1/../../config.yaml")[0]==404
    finally:server.shutdown();server.server_close();thread.join(timeout=5)
