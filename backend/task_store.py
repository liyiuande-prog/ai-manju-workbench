"""Atomic local checkpoints shared by production, Agent and delivery tasks."""
from datetime import datetime,timezone
import json
import os
import re
import tempfile
import threading
import heapq

LOCK=threading.RLock()
SUMMARY_CACHE={}
SUMMARY_FIELDS=('id','projectId','kind','status','message','episodeId','sourceRevision','planId','nextPhase',
                'owner','updatedAt','filename','subtitleFilename','bytes','completedClips','action')


def summary(value):
    result={key:value[key] for key in SUMMARY_FIELDS if key in value}
    if isinstance(result.get('message'),str):result['message']=result['message'][:2000]
    return result


def task_path(store,id):
    if not isinstance(id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,150}',id):raise ValueError('任务标识无效')
    folder=store.root/'tasks'
    if not folder.resolve().is_relative_to(store.root.resolve()):raise ValueError('任务目录超出项目范围')
    if folder.exists() and (folder.is_symlink() or getattr(folder.lstat(),'st_file_attributes',0)&1024):raise ValueError('任务目录包含链接')
    return folder/(id+'.json')


def _project_id(store):
    project_id=store.load().get('projectId')
    if not project_id and store.root.parent.name=='projects' and store.root.name.startswith('project_'):
        project_id=store.root.name
    if not project_id:
        raise ValueError('项目状态尚未初始化，无法读写任务记录')
    return project_id


def read(store,id):
    project_id=_project_id(store)
    with LOCK:
        return _read_record(store,id,project_id)


def _read_record(store,id,project_id):
    path=task_path(store,id)
    if not path.is_file():return None
    if path.is_symlink():raise ValueError('任务文件包含链接')
    value=json.loads(path.read_text(encoding='utf-8'))
    if value.get('projectId')!=project_id:
        if id.startswith('checkpoint_') and value.get('projectId') is None:
            value['projectId']=project_id
        else:
            raise ValueError('任务不属于此项目')
    return value


def write(store,id,value):
    project_id=_project_id(store)
    with LOCK:
        path=task_path(store,id);path.parent.mkdir(parents=True,exist_ok=True)
        value={**value,'id':id,'projectId':project_id,'updatedAt':datetime.now(timezone.utc).isoformat()}
        temp=None
        try:
            with tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=path.parent,suffix='.tmp',delete=False) as fh:
                json.dump(value,fh,ensure_ascii=False);fh.flush();os.fsync(fh.fileno());temp=fh.name
            os.replace(temp,path)
            SUMMARY_CACHE.pop(str(path),None)
        finally:
            if temp and os.path.exists(temp):os.unlink(temp)
        return value


def listing(store,prefix=''):
    folder=store.root/'tasks'
    if not folder.exists():return []
    values=[];project_id=_project_id(store)
    with LOCK:
        for path in folder.glob('*.json'):
            if not path.stem.startswith(prefix):continue
            if not prefix.startswith('checkpoint_') and path.stem.startswith('checkpoint_'):continue
            value=_read_record(store,path.stem,project_id)
            if value:values.append(value)
    return sorted(values,key=lambda v:v.get('updatedAt',''),reverse=True)


def summaries(store,limit=80,prefix=None):
    """Read only recent status records, caching compact fields across unchanged polls."""
    if type(limit) is not int or not 1<=limit<=300:raise ValueError('任务列表数量无效')
    project_id=_project_id(store);folder=task_path(store,'status_probe').parent
    if not folder.exists():return []
    with LOCK:
        candidates=[]
        for path in folder.glob('*.json'):
            if prefix == 'trace_':
                if not path.stem.startswith(prefix):continue
            elif not path.stem.startswith(('job_','delivery_','agent_plan_')):continue
            try:info=path.stat()
            except FileNotFoundError:continue
            candidates.append((info.st_mtime_ns,path.name,path,(info.st_mtime_ns,info.st_size,info.st_ino)))
        values=[]
        for _,_,path,stamp in heapq.nlargest(limit,candidates):
            if path.is_symlink():raise ValueError('任务文件包含链接')
            key=str(path);cached=SUMMARY_CACHE.get(key)
            if cached and cached[0]==stamp and cached[1]==project_id:value=cached[2]
            else:
                record=_read_record(store,path.stem,project_id)
                if not record:continue
                value=summary(record);SUMMARY_CACHE[key]=(stamp,project_id,value)
                while len(SUMMARY_CACHE)>1024:SUMMARY_CACHE.pop(next(iter(SUMMARY_CACHE)))
            values.append(dict(value))
    return values
