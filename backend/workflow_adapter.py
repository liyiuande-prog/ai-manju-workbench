"""Lossless UI-to-API serialization for the bundled Qwen graph."""
import json
from .paths import PROJECT_ROOT


def compile_workflow(source):
    links = {link[0]: link for link in source["links"]}
    graph = {}
    for node in source["nodes"]:
        if node["type"] in ("MarkdownNote", "Note", "Reroute"):
            continue
        if node.get("mode", 0) != 0:
            raise ValueError("不支持静默更改被禁用的工作流节点")
        values = iter(node.get("widgets_values") or [])
        inputs = {}
        for field in node.get("inputs", []):
            name = field["name"]
            if field.get("widget") and field.get("type") != "RESOLUTION_PREVIEW":
                value = next(values)
                inputs[name] = value
                if name in ("seed", "noise_seed") or (node["type"] == "PrimitiveInt" and name == "value"):
                    next(values, None)  # UI-only control_after_generate widget.
            if field.get("link") is not None:
                link = links[field["link"]]
                inputs[name] = [str(link[1]), link[2]]
        graph[str(node["id"])] = {"class_type": node["type"], "inputs": inputs}
    return graph


if __name__ == "__main__":
    root = PROJECT_ROOT
    source = json.loads((root / "workflows/qwenimage2k.json").read_text(encoding="utf-8"))
    graph = compile_workflow(source)
    (root / "frontend/js/qwen_workflow.js").write_text("// Derived from workflows/qwenimage2k.json; keep source nodes unchanged.\nwindow.MANJU_QWEN_TEMPLATE = " + json.dumps(graph, ensure_ascii=False, indent=2) + ";\n", encoding="utf-8")
