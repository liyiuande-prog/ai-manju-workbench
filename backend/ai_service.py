"""Local API profiles and a constrained, reviewable production assistant."""
import base64
import io
import json
import mimetypes
import os
from pathlib import Path
import tempfile
import threading
import time
from urllib.parse import urlparse

import requests
from . import style_presets
from . import creative_context
from . import execution_trace

LOCK = threading.RLock()
API_TYPES = ('auto', 'chat_completions', 'responses')


def _api_type(value):
    if value not in API_TYPES:
        raise ValueError('接口类型请选择自动、Chat Completions 或 Responses')
    return value


def _endpoint(settings):
    base = settings['baseUrl'].rstrip('/')
    inferred = None
    for suffix, kind in (('/chat/completions', 'chat_completions'), ('/responses', 'responses'), ('/response', 'responses')):
        if base.endswith(suffix):
            base, inferred = base[:-len(suffix)], kind
            break
    configured = _api_type(settings.get('apiType', 'auto'))
    return base, (inferred or 'chat_completions') if configured == 'auto' else configured


def _request_body(settings, system, user_content, requested, api_type):
    if api_type == 'responses':
        content = [{'type': 'input_text', 'text': user_content}] if isinstance(user_content, str) else [
            {'type': 'input_text', 'text': part['text']} if part['type'] == 'text' else
            {'type': 'input_image', 'image_url': part['image_url']['url']} for part in user_content]
        return {'model': settings['model'], 'instructions': system, 'input': [{'role': 'user', 'content': content}],
                'max_output_tokens': requested, 'stream': True, 'store': False}
    return {'model': settings['model'], 'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user_content}],
            'max_tokens': requested, 'stream': True}
TASKS = {
    "script": "你是漫剧编剧。整理剧情节奏、人物动机、对白和场景，用中文输出可直接制作的剧本。",
    "characters": "你是角色设定师。提取角色并写出独立的外观参考图英文提示词。",
    "scenes": "你是场景设计师。提取需要的场景并写出无人空景英文提示词。",
    "props": "你是道具设计师。提取关键道具并写出白底道具设定英文提示词。",
    "storyboard": "你是分镜导演。拆成每段5秒、单一动作的镜头；对白必须能在5秒内自然说完。生成视频英文提示词。不要假设已有参考图片。",
    "review": "你是漫剧审片导演。检查剧本、分镜节奏、人物一致性、镜头轴线和衔接，输出具体可执行的修改建议。",
    "chat": "你是AI漫剧制作助手，协助剧本、角色、分镜、提示词与制作规划。"
}


def _read(root):
    path = root / "ai-config.json"
    value = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if "profiles" not in value:
        value["profiles"] = ([{"id":"default", "name":"默认模型服务", "baseUrl":value.get("baseUrl", ""),
                               "model":value.get("model", ""), "apiKey":value.get("apiKey", "")}]
                             if value.get("baseUrl") else [])
    value.setdefault("defaults", {"agent":"default", "image":"builtin-image", "video":"builtin-video"})
    value.setdefault("workflows", [])
    return value


def _write(root, value):
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False, suffix=".tmp") as fh:
        json.dump(value, fh, ensure_ascii=False)
        temp = fh.name
    os.replace(temp, root / "ai-config.json")


def _profile(value, profile_id=None):
    selected = profile_id or value["defaults"].get("agent")
    return next((p for p in value["profiles"] if p["id"] == selected), {})


def config(root):
    with LOCK:
        value = _read(root)
        selected = _profile(value)
        return {"baseUrl":selected.get("baseUrl", ""), "model":selected.get("model", ""),
                "apiType":selected.get('apiType', 'auto'),
                "hasKey":bool(selected.get("apiKey")), "configured":bool(selected.get("baseUrl") and selected.get("model")),
                "profiles":[{k:v for k,v in p.items() if k != "apiKey"} | {"hasKey":bool(p.get("apiKey"))} for p in value["profiles"]],
                "defaults":value["defaults"], "workflows":value["workflows"],
                "comfyConfigured":bool(value.get("comfyUrl")),
                "comfyUrl":value.get("comfyUrl", "http://127.0.0.1:8188")}


def save_workspace_config(root, payload):
    from . import model_config
    with LOCK:
        previous = _read(root)
        profiles = payload.get("profiles")
        if not isinstance(profiles, list) or len(profiles) > 30:
            raise ValueError("模型服务最多配置30个")
        old = {p["id"]:p for p in previous["profiles"]}
        result, seen = [], set()
        for row in profiles:
            if not isinstance(row, dict):
                raise ValueError("模型服务配置无效")
            id = model_config.identifier(row.get("id"))
            if id in seen:
                raise ValueError("模型服务标识重复")
            seen.add(id)
            base = model_config.url(row.get("baseUrl", ""))
            name, model = row.get("name", ""), row.get("model", "")
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100 or not isinstance(model, str) or not 1 <= len(model.strip()) <= 200:
                raise ValueError("请填写服务名称和准确的模型 ID")
            key = row.get("apiKey", "")
            if not isinstance(key, str) or len(key) > 4096:
                raise ValueError("密钥格式无效")
            before = old.get(id, {})
            if before.get("apiKey") and before.get("baseUrl") != base and not key and not row.get("clearKey"):
                raise ValueError("更换服务地址时请填写新密钥或清除旧密钥")
            result.append({"id":id,"name":name.strip(),"baseUrl":base,"model":model.strip(),
                           "apiType":_api_type(row.get('apiType', before.get('apiType', 'auto'))),
                           "apiKey":"" if row.get("clearKey") else key.strip() or before.get("apiKey", "")})
        rows = payload.get("workflows", previous["workflows"])
        if not isinstance(rows, list) or len(rows) > 30:
            raise ValueError("工作流最多配置30个")
        workflows = [model_config.workflow(w) for w in rows]
        if len({w["id"] for w in workflows}) != len(workflows):
            raise ValueError("工作流标识重复")
        defaults = payload.get("defaults", previous["defaults"])
        if not isinstance(defaults, dict):
            raise ValueError("默认分工配置无效")
        if result and defaults.get("agent") not in seen:
            raise ValueError("请选择 Agent 默认模型服务")
        for kind in ("image", "video"):
            allowed = {"builtin-"+kind} | {w["id"] for w in workflows if w["kind"] == kind}
            if defaults.get(kind) not in allowed:
                raise ValueError("默认生图或视频工作流不存在")
        previous.update(profiles=result, workflows=workflows, defaults=defaults,
                        comfyUrl=model_config.url(payload.get("comfyUrl", previous.get("comfyUrl", "http://127.0.0.1:8188"))))
        selected = _profile(previous)
        previous.update({k:selected.get(k, "") for k in ("baseUrl", "model", "apiKey")})
        _write(root, previous)
        return config(root)


def save_config(root, payload):
    if "profiles" in payload:
        return save_workspace_config(root, payload)
    base_url = str(payload.get("baseUrl", "")).strip().rstrip("/")
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("请输入有效 API Base URL，例如 https://你的服务商/v1")
    model = str(payload.get("model", "")).strip()
    if len(model) > 200:
        raise ValueError("模型名称过长")
    with LOCK:
        document = _read(root)
        value = dict(_profile(document))
        if value.get("baseUrl") and value["baseUrl"] != base_url and value.get("apiKey") and not payload.get("apiKey") and not payload.get("clearKey"):
            raise ValueError("更换 API 地址时请重新填写密钥，或勾选清除旧密钥，避免将旧密钥发送给其他服务")
        key = payload.get("apiKey")
        if key is not None and (not isinstance(key, str) or len(key) > 4096):
            raise ValueError("密钥格式无效")
        if key:
            value["apiKey"] = key.strip()
        if payload.get("clearKey"):
            value["apiKey"] = ""
        value.update(baseUrl=base_url, model=model, apiType=_api_type(payload.get('apiType', value.get('apiType', 'auto'))))
        value.setdefault("id", "default")
        value.setdefault("name", "默认模型服务")
        document["profiles"] = [p for p in document["profiles"] if p["id"] != value["id"]] + [value]
        document["defaults"]["agent"] = value["id"]
        # Keep the old format readable by older installations, with the same default.
        document.update({k:value.get(k, "") for k in ("baseUrl", "model", "apiKey")})
        _write(root, document)
        return config(root)


def connection_settings(root, payload=None, profile_id=None):
    with LOCK:
        document = _read(root)
        selected = profile_id or (payload or {}).get("id")
        value = dict(_profile(document, selected))
        if selected and not value and not (payload or {}).get("baseUrl"):
            raise ValueError("指定的模型服务不存在，请重新选择")
    if payload is not None:
        base = str(payload.get("baseUrl", value.get("baseUrl", ""))).strip().rstrip("/")
        parsed = urlparse(base)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("请输入有效的 API Base URL")
        new_key = payload.get("apiKey")
        if base != value.get("baseUrl") and value.get("apiKey") and not new_key and not payload.get("clearKey"):
            raise ValueError("更换地址时请填写新密钥，或勾选清除旧密钥")
        if new_key:
            value["apiKey"] = str(new_key).strip()
        if payload.get("clearKey"):
            value["apiKey"] = ""
        value["baseUrl"] = base
        value["model"] = str(payload.get("model", value.get("model", ""))).strip()
        value['apiType'] = _api_type(payload.get('apiType', value.get('apiType', 'auto')))
    if not value.get("baseUrl"):
        raise ValueError("请先填写 API 地址")
    return value


def headers(settings):
    value = {"Content-Type": "application/json"}
    if settings.get("apiKey"):
        value["Authorization"] = "Bearer " + settings["apiKey"]
    return value


def models(root, payload=None):
    settings = connection_settings(root, payload)
    try:
        response = requests.get(_endpoint(settings)[0] + "/models", headers=headers(settings), timeout=(10, 35))
        if not response.ok:
            raise ValueError(f"获取模型失败（HTTP {response.status_code}），可手动填写模型 ID")
        data = response.json()
        entries = data.get("data", data.get("models", []))
        names = sorted({str(row.get("id") or row.get("name")) for row in entries if isinstance(row, dict) and (row.get("id") or row.get("name"))})
        if not names:
            raise ValueError("服务未返回可用模型，可手动填写模型 ID")
        return {"models": names, "defaultModel": settings.get("model", "")}
    except requests.RequestException:
        raise ValueError("获取模型连接失败或超时，请检查地址与网络") from None


def encode_image_data_url(path, max_side=1280):
    """Read a local image file and return a compact data URL suitable for multimodal Chat Completions."""
    file_path = Path(path)
    if not file_path.is_file():
        raise ValueError("待识别的图片文件不存在")
    raw = file_path.read_bytes()
    if not raw or len(raw) > 30 * 1024 * 1024:
        raise ValueError("图片文件为空或超过 30MB 限制")
    try:
        from PIL import Image  # type: ignore
        with Image.open(io.BytesIO(raw)) as img:
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            elif img.mode == "L":
                img = img.convert("RGB")
            if max(img.width, img.height) > max_side:
                img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=86, optimize=True)
            encoded = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/jpeg;base64,{encoded}"
    except Exception:
        mime = mimetypes.guess_type(str(file_path))[0] or "image/png"
        encoded = base64.b64encode(raw).decode("ascii")
        return f"data:{mime};base64,{encoded}"


def _build_user_content(text, images=None):
    if not images:
        return text
    parts = [{"type": "text", "text": text}]
    for item in images:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        data_url = item.get("dataUrl")
        if not data_url and item.get("path"):
            data_url = encode_image_data_url(item["path"])
        if not data_url:
            continue
        if label:
            parts.append({"type": "text", "text": label})
        parts.append({"type": "image_url", "image_url": {"url": data_url}})
    return parts if len(parts) > 1 else text


def _mentions_token_limit(response):
    try:
        body = str(getattr(response, "text", "") or "").lower()
    except Exception:
        return False
    return any(key in body for key in ("max_tokens", "max_output_tokens", "max_completion_tokens"))


def _normalize_response(data, pieces=None):
    status = data.get('status')
    if status == 'incomplete' and (data.get('incomplete_details') or {}).get('reason') == 'max_output_tokens':
        finish = 'length'
    elif status == 'completed':
        finish = 'stop'
    else:
        raise ValueError('Responses 生成失败或未完成；未写入不完整结果，请检查服务商状态')
    text = ''.join(part.get('text', '') for item in data.get('output', [])
                   if item.get('type') == 'message' and item.get('role', 'assistant') == 'assistant'
                   for part in item.get('content', []) if part.get('type') == 'output_text')
    if not text and pieces:
        text = ''.join(pieces)
    usage = data.get('usage') or {}
    return {'choices': [{'finish_reason': finish, 'message': {'content': text}}],
            'usage': {'completion_tokens': usage.get('output_tokens'), 'total_tokens': usage.get('total_tokens')}}


def _response_data(response, api_type='chat_completions'):
    content_type = response.headers.get('Content-Type', '')
    if not isinstance(content_type, str) or 'text/event-stream' not in content_type.lower():
        data = response.json()
        return _normalize_response(data) if api_type == 'responses' else data
    pieces, finish, usage = [], None, {}
    chunks = 0
    last_progress = 0
    for line in response.iter_lines(chunk_size=1024):
        if not line:
            continue
        line = line.decode('utf-8') if isinstance(line, bytes) else line
        if not line.startswith('data:'):
            continue
        raw = line[5:].strip()
        if raw == '[DONE]':
            break
        chunk = json.loads(raw)
        event_type = chunk.get('type', '')
        if chunk.get('error') or event_type in ('error', 'response.failed'):
            raise ValueError('AI 流式响应报告服务错误，请检查模型权限与额度；未写入不完整结果')
        chunks += 1
        if api_type == 'responses':
            if event_type in ('response.completed', 'response.incomplete'):
                return _normalize_response(chunk['response'], pieces)
            if event_type == 'response.output_text.delta' and isinstance(chunk.get('delta'), str):
                pieces.append(chunk['delta'])
        if isinstance(chunk.get('usage'), dict):
            usage = chunk['usage']
        for choice in chunk.get('choices', []):
            if choice.get('index', 0) != 0:
                continue
            delta = choice.get('delta') or {}
            content = delta.get('content')
            if isinstance(content, str):
                pieces.append(content)
            if choice.get('finish_reason'):
                finish = choice['finish_reason']
        now = time.monotonic()
        if now - last_progress >= 3:
            execution_trace.emit('model.progress', '模型响应接收中' if pieces else '模型正在处理，尚未返回方案正文',
                                 outputCharacters=sum(map(len, pieces)), receivedChunks=chunks)
            last_progress = now
    if not finish:
        raise ValueError('AI 响应流中断，未收到结束标记；未写入不完整结果，请重试或检查服务商网关')
    return {'choices': [{'finish_reason': finish, 'message': {'content': ''.join(pieces)}}], 'usage': usage}


def complete(root, system, text, settings=None, max_tokens=24576, images=None):
    settings = settings or connection_settings(root)
    if not settings.get("model"):
        raise ValueError("请先获取模型并保存默认模型")
    system = creative_context.system(system)
    user_content = _build_user_content(text, images=images)
    base, api_type = _endpoint(settings)
    auto = settings.get('apiType', 'auto') == 'auto'
    switched = False
    req_headers = headers(settings)
    requested = int(max_tokens or 24576)
    escalated = False
    downgraded = False
    last_length_error = None
    start = time.monotonic()
    attempt = 0
    response = None
    try:
        while True:
            if response is not None:
                response.close()
                response = None
            attempt += 1
            execution_trace.emit('model.start', '正在请求模型，等待响应', model=settings['model'], attempt=attempt, apiType=api_type,
                                 maxTokens=requested, inputCharacters=len(system)+len(text), imageCount=len(images or []))
            response = requests.post(
                base + ('/responses' if api_type == 'responses' else '/chat/completions'),
                headers=req_headers,
                json=_request_body(settings, system, user_content, requested, api_type),
                timeout=(10, 360),
                stream=True,
            )
            execution_trace.emit('model.connected', '模型服务已响应', httpStatus=response.status_code,
                                 elapsedSeconds=round(time.monotonic()-start, 1))
            if not response.ok:
                if auto and not switched and response.status_code in (404, 405, 501):
                    api_type = 'responses' if api_type == 'chat_completions' else 'chat_completions'
                    switched = True
                    execution_trace.emit('model.retry', '当前接口不可用，尝试另一种兼容接口', apiType=api_type)
                    continue
                if response.status_code in (400, 422) and _mentions_token_limit(response):
                    if escalated and last_length_error:
                        raise ValueError(last_length_error)
                    if requested > 16384 and not downgraded:
                        requested = 16384
                        downgraded = True
                        execution_trace.emit('model.retry', '服务拒绝输出上限，降低上限后重试', maxTokens=requested)
                        continue
                if images and response.status_code in (400, 415, 422):
                    raise ValueError(f"当前模型（{settings['model']}）不支持图片多模态输入或请求被拒绝（HTTP {response.status_code}），请切换支持识图的模型后重试")
                raise ValueError(f"AI 服务返回 HTTP {response.status_code}，请检查模型权限和账户额度")
            data = _response_data(response, api_type)
            if data["choices"][0].get("finish_reason") == "length":
                usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
                used = usage.get("completion_tokens") or usage.get("total_tokens")
                detail = f"（模型 {settings['model']}，上限 {requested} tokens" + (f"，已用 {used}" if used else "") + "）"
                last_length_error = (
                    f"AI 输出超出上限{detail}；高思考档位模型（如 -high / 深度思考模型）的思考过程也会计入输出上限。请减少单次修改镜头数、集数或切到标准/中档模型后重试；未写入不完整结果"
                )
                if not escalated and not downgraded and 512 < requested < 65536:
                    requested = min(max(requested * 2, 32768), 65536)
                    escalated = True
                    execution_trace.emit('model.retry', '输出被截断，提高上限后重试', maxTokens=requested)
                    continue
                raise ValueError(last_length_error)
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("模型返回空内容")
            execution_trace.emit('model.complete', '模型正文接收完成，准备校验结果', model=settings['model'],
                                 outputCharacters=len(content), elapsedSeconds=round(time.monotonic()-start, 1),
                                 finishReason=data['choices'][0].get('finish_reason') or 'unknown')
            return content
    except (requests.exceptions.JSONDecodeError, json.JSONDecodeError):
        raise ValueError('AI 服务返回无效 JSON，可能是网关错误页或不兼容的响应格式') from None
    except requests.RequestException as exc:
        if isinstance(exc, requests.ConnectTimeout):
            reason = '建立连接超时（10秒内未连接），请检查 API 地址、网络或代理'
        elif isinstance(exc, requests.ReadTimeout):
            reason = '读取超时（360秒内未收到新数据），请检查服务商响应或缩小任务范围'
        elif isinstance(exc, requests.exceptions.SSLError):
            reason = 'TLS 证书连接失败，请检查证书或网络代理'
        elif isinstance(exc, requests.exceptions.ProxyError):
            reason = '代理连接失败，请检查本机代理设置'
        elif isinstance(exc, requests.exceptions.ChunkedEncodingError):
            reason = '响应传输中断，服务商或代理提前关闭了连接'
        elif isinstance(exc, requests.ConnectionError):
            reason = '连接断开或无法建立连接，请检查服务商、网络与代理'
        else:
            reason = '网络请求失败，请检查 API 服务与网络'
        execution_trace.emit('model.error', reason, errorType=type(exc).__name__, elapsedSeconds=round(time.monotonic()-start, 1))
        raise ValueError(f"AI 服务{reason}（已等待 {time.monotonic()-start:.1f} 秒；{type(exc).__name__}）") from None
    except (KeyError, IndexError, TypeError):
        raise ValueError(f"模型返回格式不兼容当前接口（{api_type}）") from None
    finally:
        if response is not None:
            response.close()


def test_connection(root, payload):
    import time
    settings = connection_settings(root, payload)
    start = time.monotonic()
    complete(root, "只回复 OK", "连接测试", settings=settings, max_tokens=128)
    return {"model": settings["model"], "apiType":_endpoint(settings)[1], "latencyMs": round((time.monotonic() - start) * 1000)}


def parse_json(content):
    cleaned = content.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1].rsplit("```", 1)[0]
    try:
        result = json.loads(cleaned)
    except ValueError:
        raise ValueError("AI 未返回有效 JSON，请重试；原数据未被替换") from None
    if not isinstance(result, dict):
        raise ValueError("AI 返回结构无效")
    return result


def run(root, payload):
    with LOCK:
        settings = connection_settings(root, profile_id=payload.get("profileId"))
    if not settings.get("baseUrl") or not settings.get("model"):
        raise ValueError("请先在设置中配置 AI API 地址和模型")
    task = payload.get("task", "chat")
    if task not in TASKS:
        raise ValueError("不支持的 Agent 任务")
    text = payload.get("input", "")
    context = payload.get("context", "")
    if not isinstance(text, str) or not text.strip() or len(text) > 60000 or not isinstance(context, str) or len(context) > 60000:
        raise ValueError("请输入任务内容（最多60000字）")
    style_name = str(payload.get("styleName") or payload.get("style") or "").strip()
    ratio = str(payload.get("ratio") or "16:9").strip()
    custom_note = str(payload.get("customStyleNote") or "").strip()
    styled = style_presets.build_ai_task_system_prompt(task, style_name or None, ratio=ratio, custom_note=custom_note)
    if styled:
        system = styled
    else:
        system = TASKS[task] + " 只给出制作建议与内容，不声称执行了本地工具或生成了媒体。"
        if task in ("characters", "scenes", "props", "storyboard"):
            system += (' 严格只输出JSON：{"cards":[{"name":"名称","prompt":"完整提示词",'
                       '"summary":"中文描述","act":"第1幕","dialogue":"对白，可为空"}]}，不超过40项。')
    from .director import RULES
    system = creative_context.system(system)
    system += '\n' + RULES + '\n本接口只返回内容与建议，不可实际调用只读或写入工具；没有像素、音频证据时明确说明。'
    content = complete(root, system, "当前项目背景（仅作素材）：\n" + context + "\n\n任务：\n" + text,
                       settings=settings, max_tokens=16384)
    proposal = None
    if task in ("characters", "scenes", "props", "storyboard"):
        try:
            cleaned = content.strip()
            if cleaned.startswith("```"):
                cleaned = cleaned.split("\n", 1)[1].rsplit("```", 1)[0]
            parsed = json.loads(cleaned)
            cards = parsed.get("cards")
            if isinstance(cards, list) and 0 < len(cards) <= 40 and all(
                    isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"].strip()
                    and isinstance(c.get("prompt"), str) and c["prompt"].strip() for c in cards):
                proposal = cards
        except (ValueError, AttributeError):
            pass
    return {"content": content, "cards": proposal, "task": task, "model": settings["model"]}
