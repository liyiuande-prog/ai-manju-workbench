"""Atomic local checkpoints shared by production, Agent and delivery tasks."""
from datetime import datetime,timezone
import json
import os
import re
import tempfile
import threading

LOCK=threading.RLock()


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
        finally:
            if temp and os.path.exists(temp):os.unlink(temp)
        return value


def listing(store,prefix=''):
    folder=store.root/'tasks'
    if not folder.exists():return []
    values=[]
    for path in folder.glob('*.json'):
        if not path.stem.startswith(prefix):continue
        if not prefix.startswith('checkpoint_') and path.stem.startswith('checkpoint_'):continue
        value=read(store,path.stem)
        if value:values.append(value)
    return sorted(values,key=lambda v:v.get('updatedAt',''),reverse=True)
