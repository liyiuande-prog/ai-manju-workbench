"""Local media inspection and frame extraction with the installed FFmpeg binary."""
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess


def ffmpeg():
    binary=os.environ.get("MANJU_FFMPEG") or shutil.which("ffmpeg")
    if not binary:
        try:
            import imageio_ffmpeg
            binary=imageio_ffmpeg.get_ffmpeg_exe()
        except (ImportError,RuntimeError):pass
    if not binary or not Path(binary).is_file():raise ValueError("未找到 FFmpeg，请安装或通过 MANJU_FFMPEG 指定路径")
    return str(binary)


def run(args,timeout=120):
    p=subprocess.run([ffmpeg(),"-hide_banner","-nostdin",*map(str,args)],capture_output=True,timeout=timeout)
    if p.returncode:raise ValueError("媒体处理失败，请检查源文件和磁盘空间")
    return p


def inspect(path,kind):
    path=Path(path)
    if not path.is_file() or not path.stat().st_size:raise ValueError("媒体为空或不存在")
    if kind=="image":
        from PIL import Image
        try:
            with Image.open(path) as image:
                image.verify()
            with Image.open(path) as image:return {"width":image.width,"height":image.height,"bytes":path.stat().st_size}
        except Exception:raise ValueError("图片无法解码，请重新生成") from None
    p=subprocess.run([ffmpeg(),"-hide_banner","-nostdin","-i",str(path)],capture_output=True,timeout=20)
    text=p.stderr.decode("utf-8",errors="replace")
    duration=re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)",text)
    video=re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b",text)
    if not duration or not video:raise ValueError("视频无法读取时长或画面尺寸")
    seconds=int(duration[1])*3600+int(duration[2])*60+float(duration[3])
    if seconds<=0:raise ValueError("视频时长无效")
    fps=re.search(r"([\d.]+) fps",text)
    return {"duration":seconds,"width":int(video[1]),"height":int(video[2]),"fps":float(fps[1]) if fps else 24,
            "hasAudio":bool(re.search(r"Audio:",text)),"bytes":path.stat().st_size}


def analyze(path,media):
    p=run(["-i",path,"-af","silencedetect=noise=-40dB:d=0.8","-vf","blackdetect=d=0.5:pix_th=0.05","-f","null","-"],timeout=120)
    text=p.stderr.decode("utf-8",errors="replace")
    ends=[(float(a),float(b)) for a,b in re.findall(r"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)",text)]
    silence=[float(v) for v in re.findall(r"silence_start:\s*([\d.]+)",text)]
    duration=media["duration"]
    trailing=duration-silence[-1] if silence and (not ends or silence[-1]>ends[-1][0]) else 0
    if ends and abs(ends[-1][0]-duration)<0.15:trailing=ends[-1][1]
    black=[{"start":float(a),"end":float(b),"duration":float(c)} for a,b,c in re.findall(r"black_start:([\d.]+) black_end:([\d.]+) black_duration:([\d.]+)",text)]
    return {"trailingSilence":round(max(0,trailing),3),"blackIntervals":black,"method":"FFmpeg 黑场/静音检测；不判断人脸、动作或剧情"}


def frame_at(path,target,seconds):
    if not math.isfinite(seconds) or seconds<0:raise ValueError("帧时间无效")
    run(["-y","-ss",f"{seconds:.3f}","-i",path,"-frames:v","1",target],timeout=45)
    if not Path(target).is_file():raise ValueError("未能提取指定位置画面")


def selected_tail(root,project_id,card_id,version,extract_frame=None):
    import hashlib
    from . import media_store
    trim=version.get('trim')
    if trim:
        key=hashlib.sha256((version['localUrl']+str(trim['out'])).encode()).hexdigest()[:20]
        name='tail_'+key+'.png';folder=media_store.owner_dir(root,project_id)
        if not (folder/name).is_file():frame_at(media_store.resolve(root,version['localUrl']),folder/name,max(trim['in'],trim['out']-0.06))
        return media_store.url_for(project_id,name)
    if version.get('lastFrameUrl'):return version['lastFrameUrl']
    if extract_frame:
        source=media_store.resolve(root,version['localUrl']);name='lastframe_'+source.stem+'.png';folder=media_store.owner_dir(root,project_id)
        extract_frame(source,folder/name)
        return media_store.url_for(project_id,name)
    return None
