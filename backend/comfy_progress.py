"""Small dependency-free ComfyUI websocket observer (no workflow mutations)."""
import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import threading
from urllib.parse import urlparse, quote


class ProgressObserver:
    def __init__(self,url,client_id,callback):
        self.url,self.client_id,self.callback=url,client_id,callback
        self.stop=threading.Event();self.sock=None
        self.thread=threading.Thread(target=self.run,daemon=True,name="comfy-progress")

    def start(self):
        self.thread.start();return self

    def close(self):
        self.stop.set()
        if self.sock:
            try:self.sock.close()
            except OSError:pass

    def read(self,n):
        data=b""
        while len(data)<n and not self.stop.is_set():
            try:chunk=self.sock.recv(n-len(data))
            except socket.timeout:continue
            if not chunk:raise OSError("websocket closed")
            data+=chunk
        if len(data)!=n:raise OSError("websocket stopped")
        return data

    def send(self,op,payload):
        mask=os.urandom(4)
        self.sock.sendall(bytes([0x80|op,0x80|len(payload)])+mask+bytes(b^mask[i%4] for i,b in enumerate(payload)))

    def connect(self):
        u=urlparse(self.url);port=u.port or (443 if u.scheme=="https" else 80)
        sock=socket.create_connection((u.hostname,port),timeout=5)
        if u.scheme=="https":sock=ssl.create_default_context().wrap_socket(sock,server_hostname=u.hostname)
        sock.settimeout(5);self.sock=sock
        key=base64.b64encode(os.urandom(16)).decode()
        path=u.path.rstrip("/")+"/ws?clientId="+quote(self.client_id)
        sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        header=b""
        while not header.endswith(b"\r\n\r\n") and len(header)<16384:header+=self.read(1)
        expected=base64.b64encode(hashlib.sha1((key+"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        lines=header.decode("latin1").split("\r\n")
        headers={k.strip().lower():v.strip() for line in lines[1:] if ":" in line for k,v in [line.split(":",1)]}
        if " 101 " not in lines[0]+" " or headers.get("sec-websocket-accept")!=expected:raise OSError("websocket upgrade refused")
        self.callback({"observerConnected":True})

    def run(self):
        fragments=b"";fragment_op=0
        try:
            self.connect()
            while not self.stop.is_set():
                try:head=self.read(2)
                except socket.timeout:continue
                fin,op=bool(head[0]&128),head[0]&15
                size=head[1]&127
                if size==126:size=struct.unpack("!H",self.read(2))[0]
                elif size==127:size=struct.unpack("!Q",self.read(8))[0]
                if size>32*1024*1024:raise OSError("frame too large")
                mask=self.read(4) if head[1]&128 else None
                payload=self.read(size)
                if mask:payload=bytes(b^mask[i%4] for i,b in enumerate(payload))
                if op==8:break
                if op==9:self.send(10,payload);continue
                if op in (1,2):fragments=payload;fragment_op=op
                elif op==0:fragments+=payload
                else:continue
                if len(fragments)>32*1024*1024:raise OSError("message too large")
                if not fin:continue
                if fragment_op==1:
                    try:self.callback(json.loads(fragments))
                    except (ValueError,TypeError,KeyError):pass
                fragments=b""
        except (OSError,ValueError):pass
        finally:
            self.close()
