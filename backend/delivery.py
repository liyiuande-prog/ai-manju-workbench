"""Project packages, selected-cut subtitles and background FFmpeg rough cuts."""
import copy
import hashlib
import json
import math
from pathlib import Path
import threading
import uuid
import zipfile

from . import media_runtime
from . import media_store
from . import production_quality as quality
from . import task_store
from . import subtitle_timing

LOCK=threading.RLock()
LIVE=set()
INFLIGHT={}


class DeliveryBlocked(ValueError):
    def __init__(self,issues):
        self.issues=issues
        super().__init__(f'有 {len(issues)} 个镜头暂时无法导出，请处理问题列表后重试')


def selected(state,episode_id=None,root=None):
    if episode_id and not any(ep['id']==episode_id for ep in (state.get('production') or {}).get('episodes',[])):raise ValueError('分集不属于当前项目')
    videos=[v for v in state['catalog']['videos'] if not episode_id or v.get('episodeId')==episode_id]
    result=[];issues=[]
    for c in videos:
        item=state.get('items',{}).get(c['id'],{});v=quality.active(item)
        reason=None
        if not v or not v.get('localUrl'):reason='尚未生成'
        elif not quality.usable(item):reason='尚未审核通过或需要复核'
        else:
            try:
                duration=float((v.get('media') or {}).get('duration') or item.get('durationOverride') or c.get('duration') or 5)
                trim=v.get('trim') or {'in':0,'out':duration}
                if not math.isfinite(duration) or not 0<=trim['in']<trim['out']<=duration+0.05:reason='所选视频裁切范围无效'
                elif root is not None and not media_store.resolve(root,v['localUrl']).is_file():reason='本地媒体文件缺失，请恢复素材或重新生成'
            except (TypeError,ValueError,KeyError):reason='媒体地址、时长或裁切范围无效'
        if reason:
            issues.append({'cardId':c['id'],'code':c.get('code',c['id']),'title':c.get('title') or c.get('name') or c['id'],'reason':reason});continue
        result.append({'card':c,'version':v,'trim':trim,'duration':trim['out']-trim['in']})
    if issues:raise DeliveryBlocked(issues)
    if not result:raise ValueError('本集没有可交付镜头')
    return result


def timecode(seconds):
    ms=round(seconds*1000);hours,ms=divmod(ms,3600000);minutes,ms=divmod(ms,60000);sec,ms=divmod(ms,1000)
    return f'{hours:02}:{minutes:02}:{sec:02},{ms:03}'


def subtitles(rows):
    blocks=[];position=0
    for row in rows:
        version=row.get('version') or {}
        if 'subtitleCues' in version:
            trim=row['trim']
            duration=float((version.get('media') or {}).get('duration') or row['card'].get('duration') or trim['out'])
            for cue in subtitle_timing.validate(version['subtitleCues'],duration):
                start,end=max(cue['start'],trim['in']),min(cue['end'],trim['out'])
                if end<=start:continue
                blocks.append(f"{len(blocks)+1}\n{timecode(position+start-trim['in'])} --> {timecode(position+end-trim['in'])}\n{cue['text']}\n")
        else:
            text=str(row['card'].get('dialogue') or '').strip()
            if text:
                blocks.append(f"{len(blocks)+1}\n{timecode(position)} --> {timecode(position+row['duration'])}\n{text}\n")
        position+=row['duration']
    return '\n'.join(blocks)


def package(root,store,state,target):
    state=copy.deepcopy(state);urls=store.media_urls(state)
    for item in state.get('items',{}).values():
        for v in item.get('versions',[]):
            urls.update(p.get('localUrl') for p in (v.get('snapshot') or {}).get('references',[]) if p.get('localUrl'))
    mapping={url:'media/'+hashlib.sha256(url.encode()).hexdigest()[:12]+'_'+Path(url).name for url in sorted(urls)}
    files={}
    for url,destination in mapping.items():
        path=media_store.resolve(root,url)
        if not path.is_file():
            path=media_store.resolve(root,url,trash=True)
        if not path.is_file():raise ValueError('归档引用的媒体文件缺失，已停止导出：'+Path(url).name)
        files[destination]=path
    def replace(value):
        if isinstance(value,str):return mapping.get(value,value)
        if isinstance(value,list):return [replace(v) for v in value]
        if isinstance(value,dict):return {k:replace(v) for k,v in value.items()}
        return value
    portable=replace(state)
    portable.update(runningJobs={},batchQueue=[],queuePaused=True,productionTask=None)
    manifest={'schemaVersion':1,'projectId':state['projectId'],'mediaMap':mapping,'files':[]}
    with zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=1) as archive:
        archive.writestr('project.json',json.dumps(portable,ensure_ascii=False,indent=2))
        for destination,path in files.items():
            digest=hashlib.sha256()
            with path.open('rb') as fh:
                for chunk in iter(lambda:fh.read(1024*1024),b''):digest.update(chunk)
            archive.write(path,destination)
            manifest['files'].append({'path':destination,'bytes':path.stat().st_size,'sha256':digest.hexdigest()})
        source=store.root/'source'
        if source.exists():
            for path in source.iterdir():
                if path.is_file() and not path.is_symlink():archive.write(path,'source/'+path.name)
        archive.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
        archive.writestr('README.txt','AI 漫剧完整项目归档\nproject.json 中的媒体路径相对于本压缩包。\n包含当前项目数据、全部保留版本与生成快照引用媒体、原始文档及校验清单。\n不包含模型服务密钥或正在运行的任务。\n')


def start(root,store,payload):
    with store.workspace_lock,store.lock:return _start(root,store,payload)


def _start(root,store,payload):
    state=store.load();store._check_revision(state,payload.get('revision'))
    kind=payload.get('kind')
    if kind not in ('package','roughcut','subtitles'):raise ValueError('导出类型无效')
    episode_id=payload.get('episodeId') if kind!='package' else None
    key=(str(store.root.resolve()),kind,episode_id,state['_revision'])
    with LOCK:
        existing=INFLIGHT.get(key)
        if existing in LIVE:return {'taskId':existing,'reused':True}
    rows=selected(state,episode_id,root=root) if kind!='package' else []
    if kind=='roughcut':media_runtime.ffmpeg()
    id='delivery_'+uuid.uuid4().hex
    record={'kind':kind,'status':'running','message':'正在准备导出','episodeId':episode_id,'sourceRevision':state['_revision']}
    task_store.write(store,id,record)
    with LOCK:LIVE.add(id);INFLIGHT[key]=id
    def work():
        folder=store.root/'deliveries'/id
        try:
            from .workspace_store import safe_path
            safe_path(folder,store.root);folder.mkdir(parents=True,exist_ok=True)
            if kind=='package':
                name='project.zip';package(root,store,state,folder/name)
            else:
                for row in rows:
                    media=row['version'].get('media') or media_runtime.inspect(media_store.resolve(root,row['version']['localUrl']),'video')
                    row['version']['media']=media
                    if not row['version'].get('trim'):row['trim']={'in':0,'out':media['duration']}
                    if row['trim']['out']>media['duration']+0.05:raise ValueError('裁切终点超过实际视频时长，请重新设置')
                    row['duration']=row['trim']['out']-row['trim']['in']
                (folder/'subtitles.srt').write_text(subtitles(rows),encoding='utf-8-sig')
                name='subtitles.srt'
                if kind=='roughcut':
                    clips=[];ratio=state.get('settings',{}).get('globalRatio','16:9')
                    width,height=(720,1280) if ratio=='9:16' else (1280,720)
                    for i,row in enumerate(rows):
                        record['message']=f'正在合成第 {i+1}/{len(rows)} 镜';record['completedClips']=i;task_store.write(store,id,record)
                        src=media_store.resolve(root,row['version']['localUrl']);dest=folder/f'clip-{i:04}.mp4'
                        media=row['version'].get('media') or media_runtime.inspect(src,'video')
                        args=['-y','-ss',row['trim']['in'],'-t',row['duration'],'-i',src]
                        if not media.get('hasAudio'):args+=['-f','lavfi','-i','anullsrc=channel_layout=stereo:sample_rate=48000']
                        args+=['-map','0:v:0','-map','0:a:0' if media.get('hasAudio') else '1:a:0',
                               '-vf',f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1',
                               '-r','24','-c:v','libx264','-preset','fast','-crf','20','-pix_fmt','yuv420p','-c:a','aac','-ar','48000','-ac','2','-t',row['duration'],'-shortest',dest]
                        media_runtime.run(args,timeout=600);clips.append(dest)
                    listing=folder/'clips.txt';listing.write_text('\n'.join("file '"+p.name+"'" for p in clips),encoding='utf-8')
                    name='roughcut.mp4';media_runtime.run(['-y','-f','concat','-safe','1','-i',listing,'-c','copy','-movflags','+faststart',folder/name],timeout=300)
                    # Only task-owned temporary clips are removed after successful assembly.
                    for path in clips:
                        if path.resolve().is_relative_to(folder.resolve()):path.unlink()
            record.update(status='complete',message='导出完成',filename=name,subtitleFilename='subtitles.srt' if rows else None,
                          subtitleTiming='优先采用逐镜校准字幕并按裁切重映射；未校准镜头使用对白区间，未做自动语音识别',bytes=(folder/name).stat().st_size)
        except Exception as exc:
            record.update(status='error',message=str(exc) if isinstance(exc,ValueError) else '导出失败，请检查本地磁盘与媒体文件')
        finally:
            try:task_store.write(store,id,record)
            finally:
                with LOCK:
                    LIVE.discard(id)
                    if INFLIGHT.get(key)==id:INFLIGHT.pop(key,None)
    try:threading.Thread(target=work,daemon=True,name='manju-delivery').start()
    except Exception:
        with LOCK:LIVE.discard(id);INFLIGHT.pop(key,None)
        record.update(status='error',message='无法启动导出，请稍后重试');task_store.write(store,id,record)
        raise ValueError(record['message']) from None
    return {'taskId':id,'reused':False}


def status(store,id):
    value=task_store.read(store,id)
    if not value or not id.startswith('delivery_'):raise ValueError('导出任务不存在')
    return task_status(value)


def task_status(value):
    value=dict(value);id=value['id']
    if value['status']=='running' and id not in LIVE:
        value.update(status='interrupted',message='导出被中断，请重新发起；原项目数据已保留')
    return value


def file(store,id,name=None):
    record=status(store,id)
    if record['status']!='complete':raise ValueError('导出尚未完成')
    name=name or record['filename']
    if name not in (record['filename'],record.get('subtitleFilename')):raise ValueError('导出文件无效')
    target=store.root/'deliveries'/id/name
    if not target.resolve().is_relative_to(store.root.resolve()) or not target.is_file():raise ValueError('导出文件不存在')
    return target
