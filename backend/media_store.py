"""Project-scoped media with compatibility for existing flat media URLs."""
from pathlib import Path
import re
import os
import uuid


def resolve(root, url, trash=False):
    if not isinstance(url,str) or not url.startswith('/media/'):
        raise ValueError('无效的本地媒体地址')
    parts=url[7:].split('/')
    if len(parts) not in (1,2) or any(not re.fullmatch(r'[A-Za-z0-9_.-]+',p) or p in ('.','..') for p in parts):
        raise ValueError('无效的媒体文件路径')
    if len(parts)==1:folder=root/('trash' if trash else 'media')
    else:
        owner,name=parts
        if owner.startswith('project_'):folder=root/'projects'/owner/('trash' if trash else 'media')
        else:folder=root/('trash' if trash else 'media')/owner
    target=folder/parts[-1]
    if not target.resolve().is_relative_to(root.resolve()):raise ValueError('媒体路径超出项目范围')
    # Reparse points are not followed even when they target another local project.
    current=target
    while current!=root and current.is_relative_to(root):
        if current.exists() and (current.is_symlink() or getattr(current.lstat(),'st_file_attributes',0)&1024):raise ValueError('媒体目录包含链接')
        current=current.parent
    return target


def owner_dir(root,project_id):
    if not re.fullmatch(r'[A-Za-z0-9_-]+',project_id or ''):raise ValueError('未选择媒体所属项目')
    folder=root/'projects'/project_id/'media' if project_id.startswith('project_') else root/'media'/project_id
    folder.mkdir(parents=True,exist_ok=True)
    return folder


def url_for(project_id,name):return f'/media/{project_id}/{name}'


def write(root,project_id,name,content):
    folder=owner_dir(root,project_id)
    if Path(name).name!=name:raise ValueError('无效的文件名')
    target=folder/name
    temp=folder/(uuid.uuid4().hex+'.tmp')
    try:temp.write_bytes(content);os.replace(temp,target)
    finally:temp.unlink(missing_ok=True)
    return url_for(project_id,name),target
