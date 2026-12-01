"""Validated, selectable ComfyUI API workflows. Built-in workflows stay intact."""
import copy
import re
from urllib.parse import urlparse

BUILTINS = {"builtin-image":"image", "builtin-video":"video"}
BINDINGS = {"prompt", "negativePrompt", "seed", "width", "height", "reference", "previousFrame"}


def url(value):
    if not isinstance(value, str):
        raise ValueError("服务地址必须为文字")
    value = value.strip().rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("请输入有效的 HTTP / HTTPS 服务地址")
    return value


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value):
        raise ValueError("配置标识只能使用字母、数字、下划线和短横线")
    return value


def workflow(value):
    if not isinstance(value, dict):
        raise ValueError("工作流配置无效")
    value = copy.deepcopy(value)
    identifier(value.get("id"))
    if value["id"] in BUILTINS or value.get("kind") not in ("image", "video"):
        raise ValueError("工作流标识或类型无效")
    if not isinstance(value.get("name"), str) or not 1 <= len(value["name"].strip()) <= 100:
        raise ValueError("请填写工作流名称（最多100字）")
    graph = value.get("graph")
    if not isinstance(graph, dict) or not 1 <= len(graph) <= 2000 or any(
        not isinstance(node, dict) or not isinstance(node.get("class_type"), str) or not isinstance(node.get("inputs"), dict)
        for node in graph.values()
    ):
        raise ValueError("请导入 ComfyUI 的 API 格式 JSON 工作流（包含 class_type 和 inputs）")
    if str(value.get("outputNode")) not in graph:
        raise ValueError("输出节点不存在，请填写保存图片或视频的节点 ID")
    bindings = value.get("bindings", [])
    if not isinstance(bindings, list) or not 1 <= len(bindings) <= 100:
        raise ValueError("请至少绑定一个提示词输入")
    seen = set()
    for binding in bindings:
        if not isinstance(binding, dict) or binding.get("source") not in BINDINGS:
            raise ValueError("工作流参数来源无效")
        node, field = str(binding.get("node")), binding.get("input")
        if node not in graph or not isinstance(field, str) or field not in graph[node]["inputs"] or (node, field) in seen:
            raise ValueError("参数绑定指向不存在或重复的节点输入")
        seen.add((node, field))
        if binding["source"] == "reference" and (type(binding.get("slot")) is not int or not 1 <= binding["slot"] <= 9):
            raise ValueError("参考图槽位必须为1–9")
    if not any(b["source"] == "prompt" for b in bindings):
        raise ValueError("请绑定 prompt 提示词输入")
    value["outputNode"] = str(value["outputNode"])
    return {key:value[key] for key in ("id", "name", "kind", "graph", "bindings", "outputNode")}


def resolve(root, kind):
    from . import ai_service
    value = ai_service._read(root)
    selected = value["defaults"].get(kind, "builtin-" + kind)
    if selected == "builtin-" + kind:
        return None
    result = next((w for w in value["workflows"] if w["id"] == selected and w["kind"] == kind), None)
    if result is None:
        raise ValueError("默认工作流不存在，请在工作台设置中重新选择")
    return workflow(result)


def build(config, item, references, previous, settings):
    import secrets
    try:
        seed = float(item.get('seed'))
        seed = int(seed) if seed.is_integer() and 0 <= seed <= 9007199254740991 else None
    except (TypeError, ValueError, OverflowError):
        seed = None
    if seed is None:
        seed = secrets.randbelow(2**32)
    graph = copy.deepcopy(config["graph"])
    ratio = item.get("ratioOverride")
    if ratio not in ("16:9", "9:16"):
        ratio = settings.get("globalRatio", "16:9")
    width, height = (768, 1376) if ratio == "9:16" else (1376, 768)
    values = {"prompt":item.get("prompt", ""), "negativePrompt":item.get("negativePrompt", ""),
              "seed":seed, "width":width, "height":height, "previousFrame":previous}
    for binding in config["bindings"]:
        source = binding["source"]
        if source == "reference":
            slot = binding["slot"] - 1
            if slot >= len(references):
                raise ValueError(f"工作流需要第 {slot+1} 张参考图")
            value = references[slot]
        else:
            value = values[source]
        if value is None:
            raise ValueError("此工作流要求上一镜尾帧，请先生成上一镜并开启衔接")
        graph[str(binding["node"])]["inputs"][binding["input"]] = value
    if references and not any(b["source"] == "reference" for b in config["bindings"]):
        raise ValueError("所选工作流尚未绑定参考图输入，请先配置参考图槽位")
    if previous and not any(b["source"] == "previousFrame" for b in config["bindings"]):
        raise ValueError("所选工作流尚未绑定尾帧输入，请配置后再使用镜头衔接")
    return {"graph":graph, "outputNode":config["outputNode"],
            "snapshot":{"workflowId":config["id"], "workflowName":config["name"], "ratio":ratio,
                        "prompt":values["prompt"], "seed":values["seed"], "graph":copy.deepcopy(graph)}}
