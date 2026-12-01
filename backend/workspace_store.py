"""Project directory management. The original story and media stay in place."""
import json
import re
import uuid
import hashlib
import os
from pathlib import Path
import shutil
import stat
import tempfile
from functools import lru_cache

from .project_store import ProjectStore, StateConflict
from . import media_store
from . import style_presets


def deleted_legacy(root, legacy_id):
    marker = root / "workspace-index.json"
    if not marker.exists():
        return False
    return legacy_id in json.loads(marker.read_text(encoding="utf-8")).get("deletedLegacyProjects", [])


def safe_path(path, boundary):
    """Reject escapes, symlinks and Windows junctions before recursive operations."""
    path, boundary = Path(path), Path(boundary).resolve()
    resolved = path.resolve()
    if resolved == boundary or not resolved.is_relative_to(boundary):
        raise ValueError("目标路径超出项目范围，已拒绝操作")
    current = path.absolute()
    while current != boundary and current.is_relative_to(boundary):
        if current.exists() or current.is_symlink():
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 1024):
                raise ValueError("项目路径包含链接或目录联接，请先检查本地目录")
        current = current.parent
    return resolved


def tree_files(path, boundary):
    safe_path(path, boundary)
    if not path.exists():
        return []
    if path.is_file():
        return [path]
    result = []
    for folder, dirs, files in os.walk(path, followlinks=False):
        for name in dirs + files:
            child = Path(folder) / name
            safe_path(child, boundary)
            if child.is_file():
                result.append(child)
    return result


def historical_media(store):
    """Protect files pinned by current data and by recoverable history."""
    urls = set()
    for path in [store.state_file, *store.backups.glob("state-*.json")]:
        if path.exists():
            safe_path(path, store.root)
            value = store.validate(json.loads(path.read_text(encoding="utf-8")))
            urls.update(store.media_urls(value))
    return urls


def other_project_media(root, base_dir, legacy_store, excluded_id):
    original_id = legacy_catalog(base_dir)["project"]["id"]
    protected = set()
    if excluded_id != original_id and not deleted_legacy(root, original_id):
        protected.update(historical_media(legacy_store))
    for path in (root / "projects").glob("project_*/state.json"):
        if path.parent.name == excluded_id:
            continue
        store = project_store(root, path.parent.name, original_id, legacy_store)
        protected.update(historical_media(store))
    return protected


def legacy_catalog(base_dir):
    source = (base_dir / "frontend/js/story_data.js").read_text(encoding="utf-8")
    return json.loads(source.split("window.MANJU_STORY_DATA =", 1)[1].strip().rstrip(";"))


@lru_cache(maxsize=16)
def _legacy_project_id(base_dir, stamp):
    return legacy_catalog(base_dir)['project']['id']


def legacy_project_id(base_dir):
    """Routing only needs the ID, not a fresh parse of the bundled full story."""
    base_dir = Path(base_dir).resolve()
    info = (base_dir / 'frontend/js/story_data.js').stat()
    return _legacy_project_id(base_dir, (info.st_mtime_ns, info.st_size, info.st_ino))


def project_store(root, project_id, legacy_id, legacy_store):
    if not project_id or project_id == legacy_id:
        if deleted_legacy(root, legacy_id):
            raise StateConflict("此项目已删除，请返回项目首页")
        return legacy_store
    if not re.fullmatch(r"project_[a-f0-9]{32}", project_id):
        raise ValueError("项目标识无效")
    folder = root / "projects" / project_id
    safe_path(folder, root)
    if not (folder / "state.json").is_file():
        raise ValueError("项目不存在")
    # Reuse the same lock across HTTP requests, including concurrent saves.
    with legacy_store.lock:
        stores = getattr(legacy_store, "workspace_stores", {})
        if project_id not in stores:
            store = ProjectStore(folder)
            store.workspace_lock = legacy_store.workspace_lock
            store.media = root / "media"
            store.trash = root / "trash"
            stores[project_id] = store
            legacy_store.workspace_stores = stores
        return stores[project_id]


def list_projects(root, base_dir, legacy_store):
    original = legacy_catalog(base_dir)
    entries = [] if original["project"].get("bootstrapOnly") or deleted_legacy(root, original["project"]["id"]) else [(original, legacy_store)]
    for path in sorted((root / "projects").glob("project_*/state.json")):
        try:
            store = project_store(root, path.parent.name, original["project"]["id"], legacy_store)
            catalog = store.load().get("catalog")
            if catalog:
                entries.append((catalog, store))
        except (ValueError, RuntimeError, OSError):
            continue
    result = []
    for fallback, store in entries:
        error = None
        try:
            state = store.load()
        except RuntimeError as exc:
            state, error = {}, str(exc)
        catalog = state.get("catalog") or fallback
        groups = ("characters", "scenes", "props", "videos")
        items = state.get("items", {})
        cards = [card for group in groups for card in catalog[group]]
        cover = next((v.get("localUrl") for card in catalog["characters"] + catalog["scenes"]
                      for v in reversed(items.get(card["id"], {}).get("versions", [])) if v.get("localUrl")), None)
        result.append({**catalog["project"], "updatedAt": state.get("_savedAt"),
                       "counts": {g: len(catalog[g]) for g in groups}, "total": len(cards),
                       "completed": sum(bool(items.get(c["id"], {}).get("versions")) for c in cards),
                       "cover": cover, "running": len(state.get("runningJobs", {})), "error": error,
                       "productionStage":(state.get("production") or {}).get("stage") or ("legacy" if cards else "source"),
                       "episodeCount":len((state.get("production") or {}).get("episodes", []))})
    return sorted(result, key=lambda p: p.get("updatedAt") or "", reverse=True)


def create_project(root, payload):
    title = payload.get("title", "")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
        raise ValueError("请输入 1–100 字的项目名称")
    summary = payload.get("summary", "")
    style = payload.get("style", "3D 半写实国漫")
    custom_style_name = payload.get("customStyleName", "")
    custom_style_note = payload.get("customStyleNote", "")
    if not isinstance(summary, str) or len(summary) > 10000 or not isinstance(style, str) or len(style) > 100:
        raise ValueError("项目简介或风格长度无效")
    if not isinstance(custom_style_name, str) or len(custom_style_name) > 100 or not isinstance(custom_style_note, str) or len(custom_style_note) > 1000:
        raise ValueError("自定义风格名称或说明过长")
    ratio = payload.get("ratio", "16:9")
    if ratio not in ("16:9", "9:16"):
        raise ValueError("请选择有效画幅")
    final_style = custom_style_name.strip() if style.strip() == "自定义风格" and custom_style_name.strip() else (style.strip() or "3D 半写实国漫")
    resolved_preset = style_presets.resolve_preset(final_style, ratio=ratio, custom_note=custom_style_note.strip())
    project_id = "project_" + uuid.uuid4().hex
    project_meta = {"id": project_id, "title": title.strip(), "summary": summary.strip(),
                    "dataVersion": 10, "styleName": final_style, "stylePresetId": resolved_preset["id"],
                    "era": "原创漫剧项目", "defaultRatio": ratio, "speakers": [], "notes": []}
    if custom_style_note.strip():
        project_meta["customStyleNote"] = custom_style_note.strip()
    catalog = {"project": project_meta,
               "characters": [], "scenes": [], "props": [], "videos": []}
    store = ProjectStore(root / "projects" / project_id)
    store.save({"initialized": True, "_revision": 0, "projectId": project_id, "dataVersion": 10,
                "production":{"version":1,"stage":"source","confirmed":False,"episodes":[]},
                "catalog": catalog, "settings": {"globalRatio": ratio}, "items": {},
                "script":"", "storySections":{"settings":"","outline":""},
                "selectedCards": {}, "batchQueue": [], "queuePaused": False, "runningJobs": {}})
    return project_id


def deletion_plan(root, base_dir, legacy_store, project_id):
    from .production import ensure_idle
    if not isinstance(project_id, str) or not project_id:
        raise ValueError("请指定要删除的项目")
    original = legacy_catalog(base_dir)
    original_id = original["project"]["id"]
    store = project_store(root, project_id, original_id, legacy_store)
    with legacy_store.workspace_lock:
        state = store.load()
        ensure_idle(state)
        if state.get("productionTask"):
            raise StateConflict("项目仍有待处理的 AI 制作任务，请先完成或重新处理该任务")
        from . import delivery
        from . import task_store
        tasks=task_store.listing(store)
        if any(t['id'] in delivery.LIVE or (t['id'].startswith('agent_plan_') and t.get('status') in ('executing','waiting')) for t in tasks):
            raise StateConflict('项目有导出或 Agent 分阶段任务，请先完成导出或暂停 Agent 任务再删除')
        title = (state.get("catalog") or original)["project"]["title"]
        if project_id == original_id:
            targets = [root / "state.json", root / "project.json", root / "backups", root / "source", root / "tasks", root / "deliveries"]
            # This directory belongs to the bundled legacy story, never other projects.
            if root.resolve() == (base_dir / "data").resolve() and original_id == "chenmo-2014-ep01":
                targets.append(base_dir / "resources" / "production" / "chenmo-2014")
        else:
            targets = [store.root]
        owned = historical_media(store)
        protected = other_project_media(root, base_dir, legacy_store, project_id)
        media = []
        for url in sorted(owned - protected):
            if not isinstance(url, str) or not url.startswith("/media/"):
                continue
            try:
                candidates = (media_store.resolve(root, url, trash=False), media_store.resolve(root, url, trash=True))
            except ValueError as exc:
                raise ValueError("项目含有无效媒体路径，已停止删除") from exc
            for path in candidates:
                safe_path(path, root)
                if path.is_file():
                    media.append(path)
        files = list(media)
        for target in targets:
            boundary = root if target.is_relative_to(root) else base_dir / "resources" / "production"
            files.extend(tree_files(target, boundary))
        files = sorted(set(files), key=lambda path: str(path))
        stamps = [(str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns) for path in files]
        digest = hashlib.sha256(json.dumps([project_id, state.get("_revision", 0), stamps, sorted(protected)], ensure_ascii=False).encode()).hexdigest()
        return {"projectId":project_id, "title":title, "revision":state.get("_revision", 0),
                "token":digest, "fileCount":len(files), "sizeBytes":sum(row[1] for row in stamps),
                "mediaCount":len(media), "sharedMediaCount":len(owned & protected),
                "directories":[str(p.resolve()) for p in targets if p.exists()],
                "_targets":targets, "_media":media, "_store":store}


def preview_deletion(root, base_dir, legacy_store, project_id):
    plan = deletion_plan(root, base_dir, legacy_store, project_id)
    return {key:value for key,value in plan.items() if not key.startswith("_")}


def delete_project(root, base_dir, legacy_store, payload):
    with legacy_store.workspace_lock:
        plan = deletion_plan(root, base_dir, legacy_store, payload.get("projectId"))
        if payload.get("token") != plan["token"]:
            raise StateConflict("项目或素材已变化，请重新查看删除范围后确认")
        if payload.get("confirmation") != plan["title"]:
            raise ValueError("请输入完整项目名称以确认删除")
        store = plan["_store"]
        # Every final absolute target is checked immediately before its removal.
        for target in plan["_targets"]:
            boundary = root if target.is_relative_to(root) else base_dir / "resources" / "production"
            tree_files(target, boundary)
        for target in plan["_targets"]:
            if target.is_dir():
                shutil.rmtree(target)
            elif target.exists():
                target.unlink()
        for path in plan["_media"]:
            safe_path(path, root)
            path.unlink(missing_ok=True)
        if payload["projectId"] == legacy_catalog(base_dir)["project"]["id"]:
            index = root / "workspace-index.json"
            value = json.loads(index.read_text(encoding="utf-8")) if index.exists() else {}
            value["deletedLegacyProjects"] = sorted(set(value.get("deletedLegacyProjects", []) + [payload["projectId"]]))
            with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=root,delete=False,suffix=".tmp") as fh:
                json.dump(value, fh, ensure_ascii=False)
                temp = fh.name
            os.replace(temp, index)
        store.deleted = True
        return {"deleted":payload["projectId"], "fileCount":plan["fileCount"], "sizeBytes":plan["sizeBytes"], "sharedMediaCount":plan["sharedMediaCount"]}
