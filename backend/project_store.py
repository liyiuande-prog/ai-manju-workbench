"""Locked local JSON storage with revision checks and recoverable media cleanup."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import copy

from . import media_store


class StateConflict(Exception):
    pass


class ProjectStore:
    def __init__(self, root: Path):
        self.root = root
        self.state_file = root / "state.json"
        self.media = root / "media"
        self.backups = root / "backups"
        self.trash = root / "trash"
        self.lock = threading.RLock()
        self.workspace_lock = threading.RLock()
        self.deleted = False
        self._revision_stamp = None
        self._cached_revision = None

    def _stamp(self):
        try:
            info = self.state_file.stat()
            return (info.st_mtime_ns, info.st_size, info.st_ino)
        except FileNotFoundError:
            return None

    def unchanged_since(self, revision):
        """Avoid parsing the whole project for unchanged progress polls."""
        with self.lock:
            if self.deleted:
                raise StateConflict("项目已删除，请返回项目首页")
            if self._cached_revision is None or self._stamp() != self._revision_stamp:
                self.load()
            return type(revision) is int and revision == self._cached_revision

    def active_project_id(self):
        manifest = self.root / "project.json"
        if not manifest.exists():
            return None
        value = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or not isinstance(value.get("id"), str) or not value["id"].strip():
            raise ValueError("活动项目标识文件无效，请从完整项目归档恢复")
        return value["id"]

    @staticmethod
    def validate(value):
        if not isinstance(value, dict) or value.get("initialized") is not True:
            raise ValueError("项目状态格式无效")
        if not isinstance(value.get("items"), dict):
            raise ValueError("已初始化项目缺少有效的 items 数据")
        if 'agentMemory' in value:
            from . import agent_workflow
            if not isinstance(value['agentMemory'],dict):raise ValueError('项目要求格式无效')
            agent_workflow.memory(value)
        if 'storySections' in value:
            from . import story_sections
            story_sections.validate(value['storySections'])
        for key in ("items", "settings", "runningJobs", "selectedCards"):
            if not isinstance(value.get(key, {}), dict):
                raise ValueError(f"项目状态 {key} 必须为对象")
        if not isinstance(value.get("batchQueue", []), list):
            raise ValueError("项目队列格式无效")
        production = value.get("production")
        if production is not None:
            if not isinstance(production, dict) or not isinstance(production.get("episodes"), list):
                raise ValueError("分集制作数据无效")
            ids = set()
            for ep in production["episodes"]:
                if not isinstance(ep, dict) or not isinstance(ep.get("id"), str) or ep["id"] in ids:
                    raise ValueError("分集标识缺失或重复")
                ids.add(ep["id"])
        catalog = value.get("catalog")
        if catalog is not None:
            if not isinstance(catalog, dict) or not isinstance(catalog.get("project"), dict):
                raise ValueError("项目素材目录格式无效")
            if catalog["project"].get("id") != value.get("projectId"):
                raise ValueError("素材目录与项目标识不一致")
            seen = set()
            for group in ("characters", "scenes", "props", "videos"):
                cards = catalog.get(group)
                if not isinstance(cards, list):
                    raise ValueError("项目素材分组无效")
                for card in cards:
                    if not isinstance(card, dict) or not isinstance(card.get("id"), str) or not card["id"] or card["id"] in seen:
                        raise ValueError("素材标识缺失或重复")
                    seen.add(card["id"])
        for item in value.get("items", {}).values():
            if not isinstance(item, dict) or not isinstance(item.get("versions", []), list) or not isinstance(item.get("refs", []), list):
                raise ValueError("素材版本或参考图格式无效")
            if any(not isinstance(v, dict) for v in item.get("versions", [])) or any(v is not None and not isinstance(v, dict) for v in item.get("refs", [])):
                raise ValueError("素材版本或参考图记录格式无效")
        revision = value.get("_revision", 0)
        if type(revision) is not int or revision < 0:
            raise ValueError("项目修订号无效")
        return value

    def load(self):
        with self.lock:
            if self.deleted:
                raise StateConflict("项目已删除，请返回项目首页")
            if not self.state_file.exists():
                self._revision_stamp = None
                self._cached_revision = 0
                return {"initialized": False, "_revision": 0}
            try:
                stamp = self._stamp()
                value = self.validate(json.loads(self.state_file.read_text(encoding="utf-8")))
                active_id = self.active_project_id()
                if active_id and value.get("projectId") != active_id:
                    raise ValueError("状态与活动项目标识不一致")
                self._revision_stamp = stamp
                self._cached_revision = value.get('_revision', 0)
                return value
            except (ValueError, OSError) as exc:
                raise RuntimeError("项目状态无法读取，请从备份恢复；原文件已保留") from exc

    def _backup(self):
        if not self.state_file.exists():
            return
        self.backups.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.state_file, self.backups / f"state-{time.time_ns()}.json")
        # Retain state history; trash is not purged because retained backups may need it.
        for old in sorted(self.backups.glob("state-*.json"), reverse=True)[30:]:
            old.unlink()

    def _write(self, value):
        self.root.mkdir(parents=True, exist_ok=True)
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root, suffix=".tmp", delete=False) as fh:
                temp_name = fh.name
                json.dump(value, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(temp_name, self.state_file)
            self._revision_stamp = self._stamp()
            self._cached_revision = value.get('_revision', 0)
        finally:
            if temp_name and Path(temp_name).exists():
                Path(temp_name).unlink()

    @staticmethod
    def _check_revision(current, expected):
        if type(expected) is not int or expected != current.get("_revision", 0):
            raise StateConflict("另一页面已更新项目。请先导出当前编辑，再刷新页面，避免覆盖较新数据。")

    def save(self, payload, background=False, manage_work=False):
        value = self.validate(copy.deepcopy(payload))
        with self.workspace_lock, self.lock:
            current = self.load()
            if 'agentMemory' not in value and 'agentMemory' in current:value['agentMemory']=copy.deepcopy(current['agentMemory'])
            if not background and not manage_work:
                if 'agentWork' in current:value['agentWork']=copy.deepcopy(current['agentWork'])
                else:value.pop('agentWork',None)
            if current.get("projectId") and value.get("projectId") != current["projectId"]:
                raise StateConflict("项目已切换，请刷新页面后再操作，不能将旧项目写入当前项目")
            if current.get("production") and not value.get("production"):
                raise StateConflict("项目已启用分集制作，请刷新工作台后再保存，避免旧页面覆盖制作进度")
            stale=value.get("_revision")!=current.get("_revision",0)
            if stale:
                if background or type(value.get("_editRevision")) is not int or value["_editRevision"]!=current.get("_editRevision",0):
                    self._check_revision(current,value.get("_revision"))
                # A worker changed output only. Merge local version edits against the
                # client's base without dropping newly generated versions.
                for id,remote in current.get('items',{}).items():
                    if id not in value['items']:value['items'][id]=copy.deepcopy(remote);continue
                    local=value['items'][id];base=(value.get('_baseItems') or {}).get(id,{})
                    local_urls={v.get('localUrl') for v in local.get('versions',[])}
                    removed=set(base.get('urls',[]))-local_urls
                    versions=[v for v in remote.get('versions',[]) if v.get('localUrl') not in removed]
                    known={v.get('localUrl') for v in versions}
                    versions += [v for v in local.get('versions',[]) if v.get('localUrl') not in known]
                    li=local.get('activeIndex',-1);local_active=local.get('versions',[])[li].get('localUrl') if 0<=li<len(local.get('versions',[])) else None
                    ri=remote.get('activeIndex',-1);remote_active=remote.get('versions',[])[ri].get('localUrl') if 0<=ri<len(remote.get('versions',[])) else None
                    chosen=local_active if local_active!=base.get('activeUrl') else remote_active
                    local['versions']=versions;local['activeIndex']=next((i for i,v in enumerate(versions) if v.get('localUrl')==chosen),len(versions)-1)
            if not background and current.get('queueEngine')=='server':
                for key in ('queueEngine','batchQueue','queuePaused','runningJobs'):value[key]=copy.deepcopy(current.get(key))
            value.pop('_baseItems',None)
            from . import story_sections
            if value.pop('_preserveProductionOnAppend', False):
                if 'storySections' not in value and 'storySections' in current:
                    value['storySections'] = current['storySections']
                if 'storyTemplate' not in value and 'storyTemplate' in current:
                    value['storyTemplate'] = current['storyTemplate']
            else:
                story_sections.synchronize(current,value)
            from .production_quality import mark_impacts
            mark_impacts(current,value)
            value = {**value, "_revision": current.get("_revision", 0) + 1,
                     "_editRevision":current.get('_editRevision',0)+(0 if background else 1),
                     "_savedAt": datetime.now(timezone.utc).isoformat()}
            actor=value.pop('_automationActor',None)
            if actor:value['_automationEdit']={'taskId':actor,'editRevision':value['_editRevision']}
            # Frequent node progress updates should not evict meaningful backups.
            meaningful=any(value.get(k)!=current.get(k) for k in ('catalog','items','script','storySections','storyTemplate','production','agentHistory','agentMemory','agentWork','settings'))
            if not background or meaningful:self._backup()
            self._write(value)
            return value

    @staticmethod
    def media_urls(state):
        urls = set()
        for item in state.get("items", {}).values():
            for record in item.get("versions", []) + item.get("refs", []):
                if not record:
                    continue
                for key in ("localUrl", "lastFrameUrl"):
                    url = record.get(key)
                    if isinstance(url, str) and url.startswith("/media/"):
                        urls.add(url)
                # Snapshots pin input files both during generation and after archival.
                snapshot = record.get("snapshot") or {}
                for ref in snapshot.get("references", []):
                    if ref.get("localUrl"):
                        urls.add(ref["localUrl"])
                previous = snapshot.get("previousVideo") or {}
                for key in ("localUrl", "lastFrameUrl"):
                    if previous.get(key):
                        urls.add(previous[key])
        for job in state.get("runningJobs", {}).values():
            for snapshot in (job.get("snapshot") or {}, job.get("inputPins") or {}):
                for ref in snapshot.get("references", []):
                    if ref.get("localUrl"):
                        urls.add(ref["localUrl"])
                previous = snapshot.get("previousVideo") or {}
                for key in ("localUrl", "lastFrameUrl"):
                    if previous.get(key):
                        urls.add(previous[key])
        return urls

    def _data_root(self) -> Path:
        if self.root.parent.name == "projects" and self.root.name.startswith("project_"):
            return self.root.parent.parent
        return self.media.parent

    def _resolve_media_path(self, url: str, trash: bool = False) -> Path:
        if not isinstance(url, str) or not url.startswith("/media/"):
            raise ValueError("备份包含无效媒体路径")
        rel = url[len("/media/"):]
        parts = rel.split("/")
        if len(parts) == 1:
            name = parts[0]
            if not name or Path(name).name != name or name in (".", ".."):
                raise ValueError("备份包含无效媒体路径")
            return (self.trash if trash else self.media) / name
        return media_store.resolve(self._data_root(), url, trash=trash)

    def remove_media(self, urls, revision, protected_urls=None):
        if not isinstance(urls, list):
            raise ValueError("urls 参数必须为数组")
        with self.workspace_lock, self.lock:
            current = self.load()
            self._check_revision(current, revision)
            referenced = self.media_urls(current) | set(protected_urls or ())
            deleted = []
            self.trash.mkdir(parents=True, exist_ok=True)
            for url in urls:
                if not isinstance(url, str) or not url.startswith("/media/") or url in referenced:
                    continue
                try:
                    path = self._resolve_media_path(url, trash=False)
                    trash_path = self._resolve_media_path(url, trash=True)
                except ValueError:
                    continue
                if path.is_file() and not path.is_symlink():
                    trash_path.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(path, trash_path)
                    deleted.append(path.name)
            return deleted

    def list_backups(self):
        with self.lock:
            rows = []
            for path in sorted(self.backups.glob("state-*.json"), reverse=True):
                try:
                    value = self.validate(json.loads(path.read_text(encoding="utf-8")))
                    rows.append({"id": path.name, "createdAt": value.get("_savedAt") or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                                 "revision": value.get("_revision", 0), "sizeBytes": path.stat().st_size,
                                 "versions": sum(len(i.get("versions", [])) for i in value.get("items", {}).values())})
                except (ValueError, OSError):
                    continue
            return rows

    def restore(self, backup_id, revision):
        if not isinstance(backup_id, str) or Path(backup_id).name != backup_id or not backup_id.startswith("state-") or not backup_id.endswith(".json"):
            raise ValueError("备份编号无效")
        with self.workspace_lock, self.lock:
            path = self.backups / backup_id
            if not path.is_file():
                raise ValueError("备份不存在")
            value = self.validate(json.loads(path.read_text(encoding="utf-8")))
            active_id = self.active_project_id()
            if active_id and value.get("projectId") != active_id:
                raise ValueError("此备份不属于活动项目，当前项目未被替换")
            try:
                current = self.load()
            except RuntimeError:
                if revision is not None:
                    raise StateConflict("项目状态已损坏，请刷新后从备份恢复")
                # The live revision is unknowable when corrupt. Start a fresh epoch
                # so a tab holding the last live revision cannot overwrite recovery.
                current = {"_revision": max(time.time_ns() // 1_000_000, max((r["revision"] for r in self.list_backups()), default=0) + 1)}
            else:
                self._check_revision(current, revision)
            if current.get("projectId") and value.get("projectId") != current["projectId"]:
                raise ValueError("此备份属于其他项目，请使用相应归档目录恢复，不能混入当前故事")
            if current.get("runningJobs"):
                raise StateConflict("存在运行中的任务，请先等待任务完成或中断后再恢复")
            resolved_pairs = []
            for url in self.media_urls(value):
                try:
                    media_path = self._resolve_media_path(url, trash=False)
                    trash_path = self._resolve_media_path(url, trash=True)
                except ValueError as exc:
                    raise ValueError("备份包含无效媒体路径") from exc
                if not media_path.is_file() and not trash_path.is_file():
                    raise ValueError(f"备份引用的媒体已丢失：{media_path.name}；当前项目未被替换")
                resolved_pairs.append((media_path, trash_path))
            self._backup()
            for media_path, trash_path in resolved_pairs:
                if not media_path.exists():
                    media_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(trash_path, media_path)
            value = {**value, "_revision": current.get("_revision", 0) + 1,
                     "_savedAt": datetime.now(timezone.utc).isoformat(), "queuePaused": True, "runningJobs": {}}
            self._write(value)
            return value
