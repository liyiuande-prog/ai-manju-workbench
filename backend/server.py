"""Local web server, Comfy Desktop proxy, and persistent media store for AI Manju Workbench."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import subprocess
import sys
import time
import uuid
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests
from .project_store import ProjectStore, StateConflict
from .workspace_store import legacy_catalog, legacy_project_id, project_store, list_projects, create_project, preview_deletion, delete_project, other_project_media
from . import ai_service
from . import production
from . import render_queue
from . import media_store
from . import project_agent
from . import shot_ops
from . import production_quality
from . import task_store
from . import delivery
from . import style_presets
from . import story_sections
from . import execution_trace


class ExclusiveHTTPServer(ThreadingHTTPServer):
    """Prevent multiple Windows instances from serving different code on one port."""
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


ThreadingHTTPServer = ExclusiveHTTPServer

from .paths import PROJECT_ROOT

BASE_DIR = PROJECT_ROOT
DATA_DIR = Path(os.environ.get("MANJU_DATA_DIR") or BASE_DIR / "data").expanduser()
if not DATA_DIR.is_absolute():
    DATA_DIR = BASE_DIR / DATA_DIR
MEDIA_DIR = DATA_DIR / "media"
STATE_FILE = DATA_DIR / "state.json"
STORE = ProjectStore(DATA_DIR)
RENDER_QUEUE = None
DEFAULT_PYAV_PYTHON = r"D:\Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI\.venv\Scripts\python.exe"

DATA_DIR.mkdir(parents=True, exist_ok=True)
MEDIA_DIR.mkdir(parents=True, exist_ok=True)

EXTRACT_LAST_FRAME_CODE = """
import json, sys
import av

video_path, out_png_path = sys.argv[1], sys.argv[2]
last_frame = None
with av.open(video_path) as container:
    stream = container.streams.video[0]
    if stream.duration and stream.time_base:
        try:
            back_pts = max(0, int(stream.duration - round(1.5 / float(stream.time_base))))
            if back_pts > 0:
                container.seek(back_pts, any_frame=False, backward=True, stream=stream)
                for frame in container.decode(video=0):
                    last_frame = frame
        except Exception:
            last_frame = None
if last_frame is None:
    with av.open(video_path) as container:
        for frame in container.decode(video=0):
            last_frame = frame
if last_frame is None:
    raise RuntimeError("视频文件中未解码到任何画面帧")
img = last_frame.to_image()
img.save(out_png_path, format="PNG")
print(json.dumps({"width": img.width, "height": img.height}))
""".strip()


def _resolve_pyav_python() -> str:
    env_py = os.environ.get("PYAV_PYTHON", "").strip()
    if env_py and Path(env_py).is_file():
        return env_py
    if Path(DEFAULT_PYAV_PYTHON).is_file():
        return DEFAULT_PYAV_PYTHON
    return sys.executable


def extract_last_frame_png(video_path: Path, out_png_path: Path) -> tuple[int, int]:
    """Extract the exact final frame from an MP4/video file into a lossless PNG."""
    if not video_path.is_file():
        raise FileNotFoundError(f"未找到视频文件: {video_path}")
    tmp_out = out_png_path.with_suffix(".tmp.png")
    try:
        try:
            import av  # type: ignore

            last_frame = None
            with av.open(str(video_path)) as container:
                stream = container.streams.video[0]
                if stream.duration and stream.time_base:
                    try:
                        back_pts = max(0, int(stream.duration - round(1.5 / float(stream.time_base))))
                        if back_pts > 0:
                            container.seek(back_pts, any_frame=False, backward=True, stream=stream)
                            for frame in container.decode(video=0):
                                last_frame = frame
                    except Exception:
                        last_frame = None
            if last_frame is None:
                with av.open(str(video_path)) as container:
                    for frame in container.decode(video=0):
                        last_frame = frame
            if last_frame is None:
                raise RuntimeError("视频文件中未解码到任何画面帧")
            img = last_frame.to_image()
            img.save(str(tmp_out), format="PNG")
            os.replace(tmp_out, out_png_path)
            return int(img.width), int(img.height)
        except ImportError:
            try:
                from . import media_runtime
                from PIL import Image
                media_runtime.run(['-y','-sseof','-1','-i',video_path,'-an','-update','1','-fps_mode','passthrough',tmp_out],timeout=45)
                with Image.open(tmp_out) as image:width,height=image.size
                os.replace(tmp_out,out_png_path)
                return width,height
            except (ValueError,ImportError,OSError,subprocess.TimeoutExpired):
                pass
            py_bin = _resolve_pyav_python()
            proc = subprocess.run(
                [py_bin, "-c", EXTRACT_LAST_FRAME_CODE, str(video_path), str(tmp_out)],
                capture_output=True,
                text=True,
                timeout=45,
            )
            if proc.returncode != 0:
                err_txt = (proc.stderr or proc.stdout or "PyAV 提取尾帧失败").strip()
                raise RuntimeError(err_txt)
            info = json.loads((proc.stdout or "{}").strip().splitlines()[-1])
            os.replace(tmp_out, out_png_path)
            return int(info.get("width") or 0), int(info.get("height") or 0)
    except Exception:
        if tmp_out.exists():
            try:
                tmp_out.unlink()
            except OSError:
                pass
        raise

PORT = int(os.environ.get("PORT", "8788"))
DEFAULT_COMFY_URL = os.environ.get("COMFY_URL", "http://127.0.0.1:8188").rstrip("/")

STATIC_FILES = {
    "/": ("frontend/pages/index.html", "text/html; charset=utf-8"),
    "/index.html": ("frontend/pages/index.html", "text/html; charset=utf-8"),
    "/styles.css": ("frontend/css/styles.css", "text/css; charset=utf-8"),
    "/story_data.js": ("frontend/js/story_data.js", "application/javascript; charset=utf-8"),
    "/app.js": ("frontend/js/app.js", "application/javascript; charset=utf-8"),
    "/workspace.js": ("frontend/js/workspace.js", "application/javascript; charset=utf-8"),
    "/production_ui.js": ("frontend/js/production_ui.js", "application/javascript; charset=utf-8"),
    "/qwen_workflow.js": ("frontend/js/qwen_workflow.js", "application/javascript; charset=utf-8"),
    "/background_ui.js": ("frontend/js/background_ui.js", "application/javascript; charset=utf-8"),
    "/workspace_settings.js": ("frontend/js/workspace_settings.js", "application/javascript; charset=utf-8"),
    "/project_agent_ui.js": ("frontend/js/project_agent_ui.js", "application/javascript; charset=utf-8"),
    "/studio_ui.js": ("frontend/js/studio_ui.js", "application/javascript; charset=utf-8"),
    "/production/prompts.txt": ("resources/production/chenmo-2014/全部提示词.txt", "text/plain; charset=utf-8"),
    "/production/analysis.txt": ("resources/production/chenmo-2014/故事分析与制作方案.txt", "text/plain; charset=utf-8"),
    "/docs/style-prompt-guide.md": ("docs/视觉风格与视频提示词通用指南.md", "text/markdown; charset=utf-8"),
}
for page in ("projects", "project", "script", "characters", "scenes", "props", "storyboard", "library", "agent", "settings", "exports", "import", "episodes", "episode"):
    STATIC_FILES[f"/{page}.html"] = (f"frontend/pages/{page}.html", "text/html; charset=utf-8")

# Publish only the explicit asset allowlist; old asset URLs remain compatible.
for asset_url, asset in tuple(STATIC_FILES.items()):
    if asset_url.endswith('.js') and asset[0].startswith('frontend/js/'):
        STATIC_FILES[f'/assets/js{asset_url}'] = asset
STATIC_FILES['/assets/css/styles.css'] = STATIC_FILES['/styles.css']

SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


def normalize_comfy_url(raw: str | None) -> str:
    candidate = (raw or "").strip() or DEFAULT_COMFY_URL
    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"无效的 ComfyUI 服务地址: {candidate}")
    return f"{parsed.scheme}://{parsed.netloc}"


def safe_card_slug(raw: str) -> str:
    cleaned = SAFE_ID_RE.sub("_", (raw or "asset").strip()).strip("_")
    return cleaned[:64] or "asset"


def detect_mime_and_ext(filename: str, content_type: str | None, media_type: str | None) -> tuple[str, str]:
    ctype = (content_type or "").split(";", 1)[0].strip().lower()
    ext = Path(filename or "").suffix.lower()
    if not ext:
        if ctype == "image/jpeg":
            ext = ".jpg"
        elif ctype == "image/webp":
            ext = ".webp"
        elif ctype == "video/webm":
            ext = ".webm"
        elif ctype == "video/quicktime":
            ext = ".mov"
        elif media_type == "video" or ctype.startswith("video/"):
            ext = ".mp4"
        else:
            ext = ".png"
    guessed_mime = mimetypes.guess_type(f"file{ext}")[0] or ctype or "application/octet-stream"
    return guessed_mime, ext


class WorkbenchHandler(BaseHTTPRequestHandler):
    """Serves the dark HTML workbench, persists media/state, and proxies ComfyUI APIs."""

    protocol_version = "HTTP/1.1"

    def _project_store(self, query):
        return project_store(DATA_DIR, query.get("projectId", [None])[0],
                             legacy_project_id(BASE_DIR), STORE)

    def log_message(self, fmt: str, *args) -> None:
        print(f"[{self.address_string()}] {fmt % args}", flush=True)

    def _send_json(self, status: int, payload: object) -> None:
        if status >= 400 and isinstance(payload, dict):
            execution_trace.fail(str(payload.get('error') or '请求失败'))
        current = execution_trace.CURRENT.get()
        if current and isinstance(payload, dict):
            if status < 400 and current[1]['status'] == 'running':
                current[1]['status'] = 'complete'
                execution_trace.emit('task.complete', '本次处理已完成')
            payload = {**payload, 'activity': execution_trace.snapshot()}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, status: int, data: bytes, content_type: str, cache_control: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _drain_body(self) -> None:
        """Consume an unread request body so an early rejection does not reset the TCP connection."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return
        remaining = min(max(length, 0), 16 * 1024 * 1024)
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 65536))
            if not chunk:
                break
            remaining -= len(chunk)

    def _resolve_target_comfy_url(self, query: dict[str, list[str]]) -> str:
        header_url = self.headers.get("X-Comfy-Url")
        query_url = query.get("comfyUrl", [None])[0]
        return normalize_comfy_url(header_url or query_url)

    def _serve_media_file(self, rel_name: str) -> None:
        try:
            file_path = media_store.resolve(DATA_DIR, f"/media/{rel_name}")
        except ValueError:
            self._send_json(400, {"error": "Invalid media filename"})
            return
        if not file_path.is_file():
            self._send_json(404, {"error": "Media file not found"})
            return

        mime_type = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
        file_size = file_path.stat().st_size
        range_header = self.headers.get("Range")

        if range_header and range_header.startswith("bytes="):
            spec = range_header[6:].split(",", 1)[0].strip()
            start_str, _, end_str = spec.partition("-")
            try:
                if not start_str:
                    suffix = int(end_str)
                    if suffix <= 0 or file_size == 0:raise ValueError('Invalid suffix range')
                    start, end = max(0, file_size - suffix), file_size - 1
                else:
                    start = int(start_str)
                    end = int(end_str) if end_str else file_size - 1
                    if start < 0:raise ValueError('Invalid range start')
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            start = max(0, start)
            end = min(file_size - 1, end)
            if start > end or start >= file_size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            chunk_len = end - start + 1
            self.send_response(206)
            self.send_header("Content-Type", mime_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.send_header("Content-Length", str(chunk_len))
            self.send_header("Cache-Control", "public, max-age=31536000")
            self.end_headers()
            with file_path.open("rb") as fh:
                fh.seek(start)
                remaining = chunk_len
                while remaining > 0:
                    buf = fh.read(min(262144, remaining))
                    if not buf:
                        break
                    self.wfile.write(buf)
                    remaining -= len(buf)
            return

        self.send_response(200)
        self.send_header("Content-Type", mime_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(file_size))
        self.send_header("Cache-Control", "public, max-age=31536000")
        self.end_headers()
        with file_path.open("rb") as fh:
            while True:
                buf = fh.read(262144)
                if not buf:
                    break
                self.wfile.write(buf)

    def _handle_health(self, comfy_url: str) -> None:
        result: dict[str, object] = {
            "ok": False,
            "comfyUrl": comfy_url,
            "systemStats": None,
            "queue": None,
            "workflows": {"qwenimage": False, "minimaxH3": False},
            "error": None,
        }
        try:
            stats_resp = requests.get(f"{comfy_url}/system_stats", timeout=4)
            stats_resp.raise_for_status()
            result["systemStats"] = stats_resp.json()

            queue_resp = requests.get(f"{comfy_url}/queue", timeout=4)
            if queue_resp.ok:
                result["queue"] = queue_resp.json()

            qwen_check = requests.get(f"{comfy_url}/object_info/SeedVR2VideoUpscaler", timeout=4)
            h3_check = requests.get(f"{comfy_url}/object_info/AICG3D_H3RenderPass2RelayVSR", timeout=4)
            result["workflows"] = {
                "qwenimage": qwen_check.ok and bool(qwen_check.json()),
                "minimaxH3": h3_check.ok and bool(h3_check.json()),
            }
            result["ok"] = True
        except Exception as exc:
            result["error"] = f"无法连接 Comfy Desktop ({comfy_url}): {exc}"

        self._send_json(200, result)

    def _proxy_to_comfy(self, method: str, comfy_subpath: str, query_str: str, comfy_url: str) -> None:
        target = f"{comfy_url}/{comfy_subpath.lstrip('/')}"
        if query_str:
            target = f"{target}?{query_str}"

        req_headers: dict[str, str] = {}
        ctype = self.headers.get("Content-Type")
        if ctype:
            req_headers["Content-Type"] = ctype

        body: bytes | None = None
        if method in ("POST", "PUT", "PATCH"):
            content_len = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(content_len) if content_len > 0 else b""

        try:
            upstream = requests.request(
                method=method,
                url=target,
                headers=req_headers,
                data=body,
                timeout=(8, 300),
            )
        except requests.RequestException as exc:
            self._send_json(502, {"error": {"message": f"ComfyUI 代理请求失败: {exc}"}})
            return

        resp_bytes = upstream.content
        resp_ctype = upstream.headers.get("Content-Type", "application/json; charset=utf-8")
        self._send_bytes(upstream.status_code, resp_bytes, resp_ctype)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/settings.html":
            self.send_response(302)
            self.send_header("Location", "/?settings=1")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if path in STATIC_FILES:
            fname, ctype = STATIC_FILES[path]
            fpath = BASE_DIR / fname
            if not fpath.is_file():
                self._send_json(404, {"error": f"Missing file: {fname}"})
                return
            self._send_bytes(200, fpath.read_bytes(), ctype)
            return

        if path.startswith("/media/"):
            self._serve_media_file(path[len("/media/"):])
            return

        if path == '/api/render/poll':
            try:
                project_id=query.get('projectId',[''])[0]
                if not project_id:raise ValueError('请指定项目')
                store=self._project_store(query)
                revision=int(query.get('revision',['-1'])[0])
                # Keep the revision and runtime snapshot consistent with queue
                # transitions and saves, without reading unchanged project JSON.
                with store.workspace_lock,store.lock:
                    unchanged=store.unchanged_since(revision)
                    state=None if unchanged else store.load()
                    if state is not None and not state.get('initialized'):raise ValueError('请先打开项目')
                    result={'ok':True,'projectId':project_id,'revision':revision if unchanged else state['_revision']}
                    if state is not None:result['state']=state
                    if RENDER_QUEUE:result.update(RENDER_QUEUE.runtime(project_id))
                self._send_json(200,result)
            except StateConflict as exc:self._send_json(409,{'error':str(exc)})
            except ValueError as exc:self._send_json(400,{'error':str(exc)})
            except Exception:self._send_json(500,{'error':'读取后台进度失败'})
            return

        if path == "/api/state":
            try:
                self._send_json(200, self._project_store(query).load())
            except Exception as exc:
                self._send_json(500, {"error": f"读取状态失败: {exc}"})
            return

        if path == '/api/agent/activity':
            try:
                if not query.get('projectId', [None])[0]:
                    raise ValueError('请指定项目')
                request_id = query.get('requestId', [None])[0]
                self._send_json(200, {'ok': True, 'activities': execution_trace.recent(self._project_store(query), request_id=request_id)})
            except ValueError as exc:
                self._send_json(400, {'error': str(exc)})
            return

        if path == '/api/studio/status':
            try:
                store=self._project_store(query);state=store.load()
                if not state.get('initialized'):raise ValueError('请先打开项目')
                jobs=RENDER_QUEUE.jobs(state['projectId'],brief=True) if RENDER_QUEUE else []
                fields=('id','card_id','kind','status','error','created','updated','node','nodeName','step','steps','progressPct','queuePosition','elapsedSeconds','statusText')
                tasks=[]
                for record in task_store.summaries(store,limit=80):
                    id=record['id']
                    if id.startswith('trace_'):continue
                    if id.startswith('job_'):
                        if id in production.JOBS or record.get('status')=='running':record=production.status(store,id)
                    elif id.startswith('delivery_'):record=delivery.task_status(record)
                    elif id.startswith('agent_plan_'):record=project_agent.task_status(record)
                    tasks.append(task_store.summary(record))
                self._send_json(200,{'ok':True,'quality':production_quality.report(state),'jobs':[{k:r.get(k) for k in fields} for r in jobs], 'tasks':tasks[:80]})
            except ValueError as exc:self._send_json(400,{'error':str(exc)})
            except Exception:self._send_json(500,{'error':'无法读取制作状态'})
            return

        if path == '/api/delivery/file':
            try:
                target=delivery.file(self._project_store(query),query.get('taskId',[''])[0],query.get('name',[None])[0])
                self.send_response(200);self.send_header('Content-Type',mimetypes.guess_type(target.name)[0] or 'application/octet-stream')
                self.send_header('Content-Disposition',f'attachment; filename="{target.name}"');self.send_header('Content-Length',str(target.stat().st_size));self.end_headers()
                with target.open('rb') as fh:
                    while chunk:=fh.read(1024*1024):self.wfile.write(chunk)
            except ValueError as exc:self._send_json(400,{'error':str(exc)})
            return

        if path == "/api/backups":
            try:
                self._send_json(200, {"ok": True, "backups": self._project_store(query).list_backups()})
            except Exception as exc:
                self._send_json(500, {"error": f"读取备份失败: {exc}"})
            return

        if path == "/api/projects":
            try:
                self._send_json(200, {"ok": True, "projects": list_projects(DATA_DIR, BASE_DIR, STORE)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})
            return

        if path == '/api/story/template':
            try:self._send_json(200,{'ok':True,**story_sections.template(self._project_store(query) if query.get('projectId') else None)})
            except (OSError,ValueError):self._send_json(500,{'error':'示例剧本无法读取'})
            return

        if path == "/api/style-presets":
            try:
                ratio = query.get("ratio", ["16:9"])[0]
                style_q = query.get("style", [""])[0]
                note_q = query.get("note", [""])[0]
                payload = {"ok": True, "presets": style_presets.list_presets(ratio=ratio)}
                if style_q:
                    payload["active"] = style_presets.resolve_preset(style_q, ratio=ratio, custom_note=note_q)
                self._send_json(200, payload)
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})
            return

        if path == "/api/render/status":
            try:
                if RENDER_QUEUE is None:raise ValueError('后台队列尚未启动')
                rows=RENDER_QUEUE.jobs(query.get('projectId',[None])[0]) if query.get('projectId') else []
                self._send_json(200,{'ok':True,'jobs':[{key:r.get(key) for key in ('id','card_id','kind','status','error','created','updated')} for r in rows]})
            except ValueError as exc:self._send_json(400,{'error':str(exc)})
            return

        if path == "/api/ai/config":
            try:
                self._send_json(200, {"ok": True, **ai_service.config(DATA_DIR)})
            except Exception:
                self._send_json(500, {"error": "AI 配置读取失败"})
            return

        if path == "/api/production/status":
            try:
                store=self._project_store(query)
                result=production.status(store,query.get('jobId',[''])[0])
                if result['status']!='running':result['state']=store.load()
                self._send_json(200, {'ok':True, **result})
            except ValueError as exc:
                self._send_json(400, {"error":str(exc)})
            return

        if path == "/api/health":
            try:
                comfy_url = self._resolve_target_comfy_url(query)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            self._handle_health(comfy_url)
            return

        if path.startswith("/comfy/"):
            try:
                comfy_url = self._resolve_target_comfy_url(query)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self._proxy_to_comfy("GET", path[len("/comfy/"):], parsed.query, comfy_url)
            return

        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        traced = parsed.path.startswith(('/api/agent/', '/api/production/', '/api/ai/', '/api/shots/'))
        query = parse_qs(parsed.query)
        origin = self.headers.get('Origin')
        # Do not create activity records for requests rejected by the origin guard.
        if traced and query.get('projectId') and (not origin or urlparse(origin).netloc == self.headers.get('Host')):
            try:
                store = self._project_store(query)
            except ValueError:
                return self._do_POST()
            titles = {'/api/agent/plan': 'Agent 读取项目并规划', '/api/agent/execute': 'Agent 执行已确认操作',
                      '/api/production/start': '提交分集制作任务', '/api/shots/align-last-frame': '分析尾帧与镜头衔接'}
            request_id = query.get('requestId', [None])[0]
            if request_id and not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', request_id):
                self._drain_body()
                self._send_json(400, {'error': '请求标识无效'})
                return
            with execution_trace.scope(store, titles.get(parsed.path, '处理项目操作'), request_id=request_id):
                return self._do_POST()
        return self._do_POST()

    def _do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        origin=self.headers.get('Origin')
        if path.startswith('/api/') and origin and urlparse(origin).netloc!=self.headers.get('Host'):
            self.close_connection=True
            self._drain_body()
            self._send_json(403,{'error':'仅允许工作台页面调用'})
            return

        if path in ('/api/studio/update','/api/delivery/start','/api/production/task-command','/api/agent/task-command'):
            origin=self.headers.get('Origin')
            if origin and urlparse(origin).netloc!=self.headers.get('Host'):
                self._send_json(403,{'error':'仅允许工作台页面调用'});return
            try:
                if not query.get('projectId',[None])[0]:raise ValueError('请指定项目')
                store=self._project_store(query);payload=self._read_json_body()
                if path=='/api/studio/update':result=production_quality.update(store,payload)
                elif path=='/api/delivery/start':result=delivery.start(DATA_DIR,store,payload)
                elif path=='/api/production/task-command':result=production.task_command(DATA_DIR,store,payload)
                else:result=project_agent.task_command(DATA_DIR,store,payload,RENDER_QUEUE)
                self._send_json(200,{'ok':True,**result})
            except StateConflict as exc:self._send_json(409,{'error':str(exc)})
            except delivery.DeliveryBlocked as exc:self._send_json(400,{'error':str(exc),'issues':exc.issues})
            except ValueError as exc:self._send_json(400,{'error':str(exc)})
            except Exception:self._send_json(500,{'error':'制作操作失败，请检查服务状态'})
            return

        if path in ('/api/agent/plan', '/api/agent/execute', '/api/agent/memory', '/api/agent/undo-preview', '/api/agent/undo'):
            origin = self.headers.get('Origin')
            if origin and urlparse(origin).netloc != self.headers.get('Host'):
                self._send_json(403, {'error':'仅允许工作台页面调用'})
                return
            try:
                if not query.get('projectId', [None])[0]:
                    raise ValueError('Agent 必须在指定项目中使用')
                payload = self._read_json_body()
                store = self._project_store(query)
                if path in ('/api/agent/undo-preview','/api/agent/undo'):
                    from . import agent_undo
                    result=agent_undo.preview(store,payload) if path.endswith('preview') else agent_undo.undo(store,payload)
                elif path.endswith('memory'):
                    from . import agent_workflow
                    result=agent_workflow.save_memory(store,payload)
                else:result = project_agent.plan(DATA_DIR, store, payload) if path.endswith('plan') else project_agent.execute(DATA_DIR, store, payload, RENDER_QUEUE)
                self._send_json(200, {'ok':True, **result})
            except StateConflict as exc:
                self._send_json(409, {'error':str(exc)})
            except ValueError as exc:
                self._send_json(400, {'error':str(exc)})
            except Exception:
                self._send_json(500, {'error':'Agent 操作失败，请检查本地服务'})
            return

        if path == '/api/shots/align-last-frame':
            origin = self.headers.get('Origin')
            if origin and urlparse(origin).netloc != self.headers.get('Host'):
                self._drain_body()
                self._send_json(403, {'error':'仅允许工作台页面调用'})
                return
            try:
                payload = self._read_json_body()
                store = self._project_store(query)
                result = shot_ops.align_with_prev_frame(DATA_DIR, store, payload, extract_frame=extract_last_frame_png)
                self._send_json(200, {'ok':True, **result})
            except StateConflict as exc:
                self._send_json(409, {'error':str(exc)})
            except ValueError as exc:
                self._send_json(400, {'error':str(exc)})
            except Exception:
                self._send_json(500, {'error':'尾帧对齐改写失败，请检查模型服务或本地文件'})
            return

        if path in ('/api/render/enqueue','/api/render/command'):
            try:
                if RENDER_QUEUE is None:raise ValueError('后台队列未启动')
                payload=self._read_json_body();id=payload.get('projectId')
                result=RENDER_QUEUE.enqueue(id,payload.get('cardIds')) if path.endswith('enqueue') else RENDER_QUEUE.command(id,payload.get('action'),payload.get('cardId'))
                self._send_json(200,{'ok':True,**result})
            except StateConflict as exc:self._send_json(409,{'error':str(exc)})
            except ValueError as exc:self._send_json(400,{'error':str(exc)})
            except Exception:self._send_json(500,{'error':'后台队列操作失败，请检查本地服务'})
            return

        if path in ("/api/ai/config", "/api/ai/run", "/api/ai/models", "/api/ai/test"):
            origin = self.headers.get("Origin")
            if origin and urlparse(origin).netloc != self.headers.get("Host"):
                self._send_json(403, {"error": "仅允许工作台页面调用"})
                return
            try:
                payload = self._read_json_body()
                handlers = {"/api/ai/config":ai_service.save_config, "/api/ai/run":ai_service.run,
                            "/api/ai/models":ai_service.models, "/api/ai/test":ai_service.test_connection}
                if path == '/api/ai/run':
                    from . import creative_context
                    with creative_context.using(self._project_store(query).load()):result = handlers[path](DATA_DIR,payload)
                else:result = handlers[path](DATA_DIR, payload)
                self._send_json(200, {"ok": True, **result})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception:
                self._send_json(500, {"error": "AI 请求失败，请检查本地配置"})
            return

        if path in ("/api/production/source", "/api/production/confirm", "/api/production/start", "/api/production/append-episode"):
            origin = self.headers.get("Origin")
            if origin and urlparse(origin).netloc != self.headers.get("Host"):
                self._drain_body()
                self._send_json(403, {"error": "拒绝跨站制作任务请求"})
                return
            try:
                payload = self._read_json_body()
                store = self._project_store(query)
                if path.endswith("start"):
                    result = production.start(DATA_DIR, store, payload)
                    result['state']=store.load()
                elif path.endswith("append-episode"):
                    result = production.append_manual_episode(store, payload)
                else:
                    saved = (production.import_source if path.endswith("source") else production.confirm)(store, payload)
                    result = {"revision":saved["_revision"]}
                self._send_json(200, {"ok":True, **result})
            except StateConflict as exc:
                self._send_json(409, {"error":str(exc)})
            except ValueError as exc:
                self._send_json(400, {"error":str(exc)})
            except Exception:
                self._send_json(500, {"error":"制作任务处理失败，原数据已保留"})
            return

        if path == "/api/projects":
            try:
                with STORE.workspace_lock:
                    project_id = create_project(DATA_DIR, self._read_json_body())
                self._send_json(201, {"ok": True, "projectId": project_id})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})
            return

        if path in ("/api/projects/delete-preview", "/api/projects/delete"):
            origin = self.headers.get("Origin")
            if origin and urlparse(origin).netloc != self.headers.get("Host"):
                self._send_json(403, {"error":"只允许工作台页面删除项目"})
                return
            try:
                payload = self._read_json_body()
                result = preview_deletion(DATA_DIR, BASE_DIR, STORE, payload.get("projectId")) if path.endswith("preview") else delete_project(DATA_DIR, BASE_DIR, STORE, payload)
                self._send_json(200, {"ok":True, **result})
            except StateConflict as exc:
                self._send_json(409, {"error":str(exc)})
            except ValueError as exc:
                self._send_json(400, {"error":str(exc)})
            except RuntimeError as exc:
                self._send_json(400, {"error":str(exc)})
            except Exception:
                self._send_json(500, {"error":"无法完成文件清理，请检查文件占用或目录权限后重试"})
            return

        if path == "/api/state":
            try:
                payload = self._read_json_body()
                saved = self._project_store(query).save(payload)
                self._send_json(200, {"ok": True, "revision": saved["_revision"], "savedAt": saved["_savedAt"], "editRevision":saved.get('_editRevision',0),"state":saved})
            except StateConflict as exc:
                self._send_json(409, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": f"保存状态失败: {exc}"})
            return

        if path == "/api/backups/restore":
            try:
                payload = self._read_json_body()
                saved = self._project_store(query).restore(payload.get("backupId"), payload.get("revision"))
                self._send_json(200, {"ok": True, "revision": saved["_revision"]})
            except StateConflict as exc:
                self._send_json(409, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": f"恢复备份失败: {exc}"})
            return

        if path == "/api/media/save-from-comfy":
            try:
                payload = self._read_json_body()
                comfy_url = normalize_comfy_url(payload.get("comfyUrl") or self.headers.get("X-Comfy-Url"))
                filename = str(payload.get("filename") or "").strip()
                subfolder = str(payload.get("subfolder") or "").strip()
                file_type = str(payload.get("type") or "output").strip()
                card_id = safe_card_slug(str(payload.get("cardId") or "asset"))
                media_type = str(payload.get("mediaType") or "image").strip()
                if not filename:
                    self._send_json(400, {"error": "缺少 ComfyUI 输出文件名"})
                    return

                qs = urlencode({"filename": filename, "subfolder": subfolder, "type": file_type})
                resp = requests.get(f"{comfy_url}/view?{qs}", timeout=(10, 300))
                resp.raise_for_status()
                if not resp.content:
                    self._send_json(502, {"error": "ComfyUI 返回空文件"})
                    return

                mime_type, ext = detect_mime_and_ext(filename, resp.headers.get("Content-Type"), media_type)
                local_name = f"{card_id}_{int(time.time())}_{uuid.uuid4().hex[:6]}{ext}"
                out_path = MEDIA_DIR / local_name
                out_path.write_bytes(resp.content)

                result_payload = {
                    "ok": True,
                    "localUrl": f"/media/{local_name}",
                    "filename": local_name,
                    "mimeType": mime_type,
                    "sizeBytes": len(resp.content),
                    "comfyFile": {"filename": filename, "subfolder": subfolder, "type": file_type},
                }

                if media_type == "video":
                    lf_name = f"lastframe_{out_path.stem}.png"
                    lf_path = MEDIA_DIR / lf_name
                    try:
                        lf_w, lf_h = extract_last_frame_png(out_path, lf_path)
                        result_payload["lastFrameUrl"] = f"/media/{lf_name}"
                        result_payload["lastFrameWidth"] = lf_w
                        result_payload["lastFrameHeight"] = lf_h
                    except Exception as lf_exc:
                        result_payload["lastFrameError"] = str(lf_exc)

                self._send_json(200, result_payload)
            except Exception as exc:
                self._send_json(500, {"error": f"缓存媒体文件失败: {exc}"})
            return

        if path == "/api/media/extract-last-frame":
            try:
                payload = self._read_json_body()
                local_url = str(payload.get("localUrl") or "").strip()
                if not local_url.startswith("/media/"):
                    self._send_json(400, {"error": "无效的本地视频路径"})
                    return
                try:
                    video_path = media_store.resolve(DATA_DIR, local_url)
                except ValueError:
                    self._send_json(400, {"error": "无效的本地视频路径"})
                    return
                if not video_path.is_file():
                    self._send_json(404, {"error": "本地视频文件不存在，无法提取最后一帧"})
                    return

                parts = local_url[len("/media/"):].split("/")
                lf_name = f"lastframe_{video_path.stem}.png"
                lf_path = video_path.parent / lf_name
                lf_url = media_store.url_for(parts[0], lf_name) if len(parts) == 2 else f"/media/{lf_name}"
                if lf_path.is_file() and lf_path.stat().st_size > 0:
                    self._send_json(200, {"ok": True, "localUrl": lf_url, "filename": lf_name, "cached": True})
                    return

                lf_w, lf_h = extract_last_frame_png(video_path, lf_path)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "localUrl": lf_url,
                        "filename": lf_name,
                        "width": lf_w,
                        "height": lf_h,
                        "cached": False,
                    },
                )
            except Exception as exc:
                self._send_json(500, {"error": f"提取视频最后一帧失败: {exc}"})
            return

        if path == "/api/media/delete":
            try:
                payload = self._read_json_body()
                with STORE.workspace_lock:
                    store = self._project_store(query)
                    protected = other_project_media(DATA_DIR, BASE_DIR, STORE, store.load().get("projectId") or legacy_catalog(BASE_DIR)["project"]["id"])
                    deleted = store.remove_media(payload.get("urls", []), payload.get("revision"), protected)
                self._send_json(200, {"ok": True, "deleted": deleted, "recoverable": True})
            except StateConflict as exc:
                self._send_json(409, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": f"清理本地媒体文件失败: {exc}"})
            return

        if path == "/api/media/upload":
            try:
                payload = self._read_json_body()
                data_url = str(payload.get("dataUrl") or "").strip()
                orig_name = str(payload.get("filename") or "ref.png").strip()
                card_id = safe_card_slug(str(payload.get("cardId") or "custom"))
                if not data_url:
                    self._send_json(400, {"error": "缺少图片数据"})
                    return

                match = re.match(r"^data:([^;,]+);base64,([\s\S]+)$", data_url)
                if not match:
                    self._send_json(400, {"error": "图片 DataURL 格式无效"})
                    return
                mime_type = match.group(1).strip().lower()
                raw_bytes = base64.b64decode(match.group(2))
                if not raw_bytes or len(raw_bytes) > 30 * 1024 * 1024:
                    self._send_json(400, {"error": "图片大小无效或超过 30MB 限制"})
                    return

                _, ext = detect_mime_and_ext(orig_name, mime_type, "image")
                local_name = f"ref_{card_id}_{int(time.time())}_{uuid.uuid4().hex[:6]}{ext}"
                out_path = MEDIA_DIR / local_name
                out_path.write_bytes(raw_bytes)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "localUrl": f"/media/{local_name}",
                        "filename": local_name,
                        "mimeType": mime_type,
                        "sizeBytes": len(raw_bytes),
                    },
                )
            except Exception as exc:
                self._send_json(500, {"error": f"上传本地参考图失败: {exc}"})
            return

        if path == "/api/comfy/upload-ref":
            try:
                payload = self._read_json_body()
                comfy_url = normalize_comfy_url(payload.get("comfyUrl") or self.headers.get("X-Comfy-Url"))
                local_url = str(payload.get("localUrl") or "").strip()
                comfy_file = payload.get("comfyFile") or {}

                img_bytes: bytes | None = None
                upload_name = f"manju_ref_{int(time.time())}_{uuid.uuid4().hex[:6]}.png"
                mime_type = "image/png"

                if local_url.startswith("/media/"):
                    try:
                        fpath = media_store.resolve(DATA_DIR, local_url)
                    except ValueError:
                        fpath = None
                    if fpath and fpath.is_file():
                        img_bytes = fpath.read_bytes()
                        mime_type = mimetypes.guess_type(str(fpath))[0] or "image/png"
                        upload_name = f"manju_{fpath.name}"

                if img_bytes is None and isinstance(comfy_file, dict) and comfy_file.get("filename"):
                    qs = urlencode(
                        {
                            "filename": comfy_file["filename"],
                            "subfolder": comfy_file.get("subfolder", ""),
                            "type": comfy_file.get("type", "output"),
                        }
                    )
                    resp = requests.get(f"{comfy_url}/view?{qs}", timeout=(10, 120))
                    resp.raise_for_status()
                    img_bytes = resp.content
                    mime_type = resp.headers.get("Content-Type", "image/png").split(";", 1)[0].strip()
                    ext = Path(str(comfy_file["filename"])).suffix or ".png"
                    upload_name = f"manju_ref_{int(time.time())}_{uuid.uuid4().hex[:6]}{ext}"

                if not img_bytes:
                    self._send_json(404, {"error": "未找到可上传到 ComfyUI 的参考图片文件"})
                    return

                up_resp = requests.post(
                    f"{comfy_url}/upload/image",
                    files={"image": (upload_name, img_bytes, mime_type)},
                    data={"overwrite": "true", "type": "input"},
                    timeout=(10, 120),
                )
                up_resp.raise_for_status()
                up_json = up_resp.json()
                name = str(up_json.get("name") or "").strip()
                subfolder = str(up_json.get("subfolder") or "").strip()
                if not name:
                    self._send_json(502, {"error": "ComfyUI /upload/image 未返回文件名"})
                    return
                comfy_ref = f"{subfolder}/{name}" if subfolder else name
                self._send_json(200, {"ok": True, "name": comfy_ref})
            except Exception as exc:
                self._send_json(500, {"error": f"同步参考图到 ComfyUI 失败: {exc}"})
            return

        if path.startswith("/comfy/"):
            if path == "/comfy/prompt" and self.headers.get("X-Manju-Kind") == "video":
                try:
                    store = project_store(DATA_DIR, self.headers.get("X-Manju-Project"), legacy_catalog(BASE_DIR)["project"]["id"], STORE)
                    if not production.readiness(store.load(), self.headers.get("X-Manju-Episode"))["ready"]:
                        self.close_connection = True
                        self._send_json(409, {"error":{"message":"请先完成本集分镜分析并生成全部必需素材"}})
                        return
                except ValueError as exc:
                    self.close_connection = True
                    self._send_json(400, {"error":{"message":str(exc)}})
                    return
            try:
                comfy_url = self._resolve_target_comfy_url(query)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self._proxy_to_comfy("POST", path[len("/comfy/"):], parsed.query, comfy_url)
            return

        self._send_json(404, {"error": "Not found"})


def main() -> None:
    global RENDER_QUEUE
    ThreadingHTTPServer.daemon_threads = True
    server = ThreadingHTTPServer(("127.0.0.1", PORT), WorkbenchHandler)
    RENDER_QUEUE=render_queue.RenderQueue(DATA_DIR,BASE_DIR,STORE,extract_last_frame_png)
    RENDER_QUEUE.start()
    project_agent.start_worker(DATA_DIR,BASE_DIR,STORE,RENDER_QUEUE)
    print(f"AI Manju Workbench running at http://127.0.0.1:{PORT}", flush=True)
    print(f"Default Comfy Desktop API target: {DEFAULT_COMFY_URL}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.", flush=True)
    finally:
        RENDER_QUEUE.stop_event.set()
        server.server_close()


if __name__ == "__main__":
    main()
