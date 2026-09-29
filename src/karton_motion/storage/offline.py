"""Process-level network guard for reproducible offline inference tests."""
import ipaddress
import os
import socket


class OfflineGuard:
    def __init__(self,allow_loopback=True):
        self.allow_loopback=allow_loopback
        self.blocked=[]

    def __enter__(self):
        self.original=socket.socket.connect
        self.original_ex=socket.socket.connect_ex
        guard=self
        def allowed(address):
            if not isinstance(address,tuple):return False
            try:return guard.allow_loopback and ipaddress.ip_address(address[0]).is_loopback
            except ValueError:return guard.allow_loopback and address[0]=="localhost"
        def connect(sock,address):
            if not allowed(address):
                guard.blocked.append(str(address[0]))
                raise RuntimeError("Offline mode blocked a nonlocal connection")
            return guard.original(sock,address)
        def connect_ex(sock,address):
            if not allowed(address):
                guard.blocked.append(str(address[0]))
                raise RuntimeError("Offline mode blocked a nonlocal connection")
            return guard.original_ex(sock,address)
        socket.socket.connect=connect
        socket.socket.connect_ex=connect_ex
        for key in ("HF_HUB_OFFLINE","TRANSFORMERS_OFFLINE","HF_HUB_DISABLE_TELEMETRY"):
            os.environ[key]="1"
        os.environ["GRADIO_ANALYTICS_ENABLED"]="False"
        return self

    def __exit__(self,*_):
        socket.socket.connect=self.original
        socket.socket.connect_ex=self.original_ex
