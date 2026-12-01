"""Universal visual-style image and MiniMax H3 Ref2VA video prompt presets.

Single source of truth shared by:
- Create New Project & Add Card UI (`/api/style-presets`)
- Project Agent (`project_agent.py`)
- Episode auto-production (`production.py`)
- Single-shot prompt rewriter (`shot_ops.py`)
- Standalone AI helper (`ai_service.py`)
- Exported Markdown style reference manual (`docs/视觉风格与视频提示词通用指南.md`)

The default `3D 半写实国漫` preset is directly extracted and generalized from
the battle-tested `chenmo-2014-ep01` production blueprint (`production/chenmo-2014/build_story.py`).
"""
from __future__ import annotations

import copy
from . import director
from typing import Any

H3_TIMECODE_TABLE = (
    {"nominalSeconds": 4, "alignedFrames": 107, "alignedSeconds": "00:04.458", "vocalStart": "00:00.350", "vocalEndMax": "00:04.050", "maxChineseChars": 18},
    {"nominalSeconds": 5, "alignedFrames": 124, "alignedSeconds": "00:05.167", "vocalStart": "00:00.350", "vocalEndMax": "00:04.700", "maxChineseChars": 24},
    {"nominalSeconds": 6, "alignedFrames": 158, "alignedSeconds": "00:06.583", "vocalStart": "00:00.350", "vocalEndMax": "00:06.100", "maxChineseChars": 30},
    {"nominalSeconds": 7, "alignedFrames": 175, "alignedSeconds": "00:07.292", "vocalStart": "00:00.350", "vocalEndMax": "00:06.800", "maxChineseChars": 34},
    {"nominalSeconds": 8, "alignedFrames": 192, "alignedSeconds": "00:08.000", "vocalStart": "00:00.350", "vocalEndMax": "00:07.500", "maxChineseChars": 40},
)

VIDEO_TRANSITION_RULES = {
    "continuous": (
        "Stay on the existing side of the action axis. Achieve any change of framing or attention through "
        "a smooth motivated camera move (tilt, pan, dolly, pull-back or focus rack) or physical walk-in "
        "rather than an unannounced cut or teleportation. Preserve the established background direction while subjects move."
    ),
    "occlusion": (
        "The opening is fully occluded. Maintain that opaque cover first, and reveal the new "
        "time or location only as the same-color cover moves away. No exposed face, clothing, "
        "tree or wall is allowed to morph into another identity or location. This is one "
        "concealed transition rather than an unmotivated hard cut."
    ),
    "wipe": (
        "Start visibly from the locked opening frame, immediately sweep the near-lens foreground "
        "object completely across the lens into a brief total dark cover, and reveal the "
        "completely new time, age, clothing and location only after that full dark cover clears. "
        "Never morph exposed clothing or scenery in open view."
    ),
    "cut": (
        "Establish this new time and location cleanly from the opening frame as a single "
        "continuous camera passage, with no black-screen hold or fade."
    ),
}

VIDEO_VOCAL_MODES = {
    "dialogue": (
        "From 00:00.350 to no later than {VOCAL_END_TC}, <Subject N> (S1) speaks crisply with "
        "{VOICE_TIMBRE_EN}: <d>[Chinese] {符合人物语气与可用时长的对白}</d> Synchronize only this speaker's lips "
        "to the actual syllables, keep all listeners closed-lipped and finish the vocal event "
        "before the final landing."
    ),
    "dialogue_exchange": (
        "Between 00:00.350 and {VOCAL_END_TC}, a motivated non-overlapping two-person exchange unfolds, only if this beat requires both turns: "
        "first during {TURN_A_START} to {TURN_A_END}, <Subject A> (S1) speaks with {VOICE_A_EN}: "
        "<d>[Chinese] {第一句台词}</d> while <Subject B> keeps lips closed; after a brief natural beat, "
        "from {TURN_B_START} to {TURN_B_END}, <Subject B> (S2) replies with {VOICE_B_EN}: "
        "<d>[Chinese] {第二句接话}</d> while <Subject A> listens closed-lipped. Finish all lip motion "
        "before the final landing."
    ),
    "voiceover": (
        "From 00:00.350 to no later than {VOCAL_END_TC}, {SPEAKER_NAME}'s inner voice (S1), "
        "{VOICE_TIMBRE_EN}, says in an off-screen voiceover: <d>[Chinese] {紧凑内心旁白}</d> "
        "while lips remain completely closed. Every visible character remains closed-lipped; "
        "the thought is not mouth-synced dialogue."
    ),
    "offscreen": (
        "From 00:00.350 to no later than {VOCAL_END_TC}, <Subject N> (S1), speaking outside "
        "the frame with {VOICE_TIMBRE_EN}, says: <d>[Chinese] {画外对白}</d> On-screen "
        "listeners keep their lips completely closed; do not transfer the off-screen voice "
        "to any visible mouth."
    ),
    "none": (
        "There is no intelligible speech, narration, singing or crowd chant in this clip. "
        "Natural breath, cloth movement, footsteps and the single described physical sound "
        "remain audible without becoming extra dialogue. Do not synthesize words from mouth "
        "movement or incidental background voices."
    ),
}


def _ratio_label(ratio: str) -> str:
    return "9:16竖版" if ratio == "9:16" else "16:9横版"


def _build_video_template(style_en: str, camera_style_en: str, motion_style_en: str, sound_hint_en: str) -> str:
    return (
        "subject_definitions:\n"
        "<Subject 1> is {主角色英文身份、年龄、脸型五官、发型与完整服装特征} from <Picture 1>.\n"
        "<Subject 2> is {主场景英文空间结构、固定地标方位与光线色温} from <Picture 2>.\n"
        "<Subject 3> is {关键道具或次要角色英文外观与尺度（按需增删，最多9图）} from <Picture 3>.\n\n"
        "summary:\n"
        "[reference generation]（若开启上一镜尾帧衔接，改为：[reference generation + keyframe completion]） "
        "{一句英文概括开场起手与本镜核心单动作}。The supplied references establish the characters and setting; "
        "the action remains a single continuous camera passage serving one clear dramatic purpose; plan a handoff only when the next shot truly continues it.\n\n"
        "retention_analysis:\n"
        "<Subject 1> (appears in [Shot 1]): fully_preserved - retain the defined identity, material, "
        "costume or spatial layout wherever visible; crop or occlusion does not create another copy of this subject.\n"
        "<Subject 2> (appears in [Shot 1]): fully_preserved - retain the defined identity, material, "
        "costume or spatial layout wherever visible; crop or occlusion does not create another copy of this subject.\n\n"
        "detailed_description:\n"
        f"{style_en}\n"
        "[Shot 1] {起镜锚点：独立起镜写 'Begin at 0.00 seconds with ...'；"
        "衔接上一镜尾帧时固定写 'The opening composition is anchored to the preceding clip's final frame at 0.00 seconds. "
        "Begin in this exact visible state: {如实描写上一镜尾帧里真实可见的人物、站位与持物；若本镜有新人物将入画，0.00s 必须如实写该区域目前无人且不要写 Keep subject count unchanged}'。} "
        "{轴线/运镜过渡：同场一镜到底写 Stay on the existing side of the action axis, smoothly continuing via motivated tilt/pan/pull-back/tracking；遮挡转场写全遮挡后再显露新时空} "
        "The live setting throughout this shot is <Subject 2>; preserve its exact spatial layout, lighting direction "
        "and natural atmosphere without duplicating spaces.\n"
        f"From 00:00.350 onward, develop the following action in chronological order: {{围绕一个主动作写清触发原因、可见动作与必要的听者反应；若有新人物/道具入画，明确写清从左门/右画外自然步入或由镜头缓拉带出，严禁凭空刷出；首次出现主体用 <Subject N> 标记}} {motion_style_en}\n"
        f"{camera_style_en} Render each referenced character as one single physical person inside the scene, "
        "never repeated reference-sheet figures. Use one motivated camera path without split screens or floating graphics. "
        "Focus on eyes, hands and the readable action; background stays subordinate. Preserve body support, hand anatomy, "
        "prop scale and contact points. Keep age, hairstyle, costume, light direction and prop count consistent throughout every passage.\n"
        "{人声事件（支持单人紧凑台词 (S1) 或双人不重叠快速接话 (S1)→(S2) / 闭口内心旁白 / 画外音 / 无台词；"
        "5秒最大发声窗口 00:00.350 至 00:04.700，按自然语速和反应分配，不要求填满，中文台词用 <d>[Chinese] 台词内容</d>，"
        "短句不必拖满5秒，有叙事作用的反应可以保留；每句说话时听者闭口，无台词时禁止编造语音）}\n"
        "Ending intent: {本镜收束/正常切镜/连续交接/集尾情绪落点，按剧情选择}. If a continuous handoff is actually planned, during the final 0.35 seconds converge gently to this landing state: "
        "{明确写清人物画面左右位置、视线方向、手势落点与运镜落幅，供下一镜尾帧无缝衔接}. "
        "Reach it by 00:05.167 (6s=00:06.583 / 7s=00:07.292 / 8s=00:08.000), retaining a small amount of natural "
        "breathing or environmental motion rather than adding a freeze-frame. Finish mouth movement and complete any "
        "hand transfer before that landing. Only when the next clip truly continues this state, avoid a last-moment "
        "cut, flash, fade, reframing jump or new gesture after it. Generate no subtitles, titles, readable numbers, "
        "brand marks or overlays; any story-specific writing is reserved for compositing.\n\n"
        "overall_soundscape:\n"
        f"{sound_hint_en}\n\n"
        "non_diegetic_music:\n"
        "N/A"
    )


_PRESETS: list[dict[str, Any]] = [
    {
        "id": "3d-donghua",
        "name": "3D 半写实国漫",
        "tagline": "源自《重返2014》实战体系 · BJD立体骨相 · 柔润瓷肌 · Qwen 2.1 四视图 + MiniMax H3 六段式",
        "sourceNote": "直接提炼自 chenmo-2014-ep01 项目的角色、场景、道具与视频分镜全套规范并通用化。",
        "aliases": [
            "3D 半写实国漫",
            "3D半写实国漫",
            "3D半写实国漫 · BJD骨相 · 近景人物戏",
            "3D国漫",
            "国漫3D",
            "半写实3D",
        ],
        "styleZh": (
            "高精度3D半写实国漫，精致BJD审美提炼的三维五官，骨相立体，柔润瓷肌与适度次表面散射，"
            "清晰三维发束，真实织物纹理，克制电影布光；不是真人摄影，不是二维平涂，不是Q版大头娃娃。"
        ),
        "styleZhEnv": (
            "高精度3D半写实国漫美术渲染，立体三维建模体积感，真实物理材质与细腻表面纹理，"
            "克制电影布光与自然环境光遮蔽；不是真人实拍摄影，不是二维平涂，不是塑料玩具场景。"
        ),
        "styleEn": (
            "High-precision 3D semi-realistic Chinese donghua, refined BJD-inspired sculpted facial geometry, "
            "soft controlled subsurface skin shading, dimensional individual hair strands, tactile fabric weave "
            "and restrained cinematic lighting. This is stylized three-dimensional animation rather than "
            "live-action photography, flat anime, a toy commercial or chibi animation."
        ),
        "negativeBase": (
            "真人摄影，真实演员，粗糙毛孔，二维插画，平涂，塑料蜡像，过曝磨皮，僵硬假人，夸张大头，短身短腿，"
            "无关品牌标志，人物身份混淆，换脸，发型漂移，服装结构不一致，额外人物，重复人物，多余肢体，"
            "融合手指，手指畸形，裁切头顶，裁切鞋底，错乱透视，水印，字幕，装饰边框，无法辨认的随机文字。"
        ),
        "templates": {
            "character": (
                "16:9横版角色四视图制作设定。高精度3D半写实国漫，精致BJD审美提炼的三维五官，骨相立体，"
                "柔润瓷肌与适度次表面散射，清晰三维发束，真实织物纹理，克制电影布光；不是真人摄影，不是二维平涂，不是Q版大头娃娃。\n"
                "【角色与时代】{年龄、身份与时代背景、身高与约八至九头身比例。脸型轮廓、眉眼鼻唇特征、发型发色与发束层次。"
                "上装、下装、鞋履与配饰的精确款式、颜色、材质及磨损程度。整体气质与神态。明确禁用元素（如不要品牌标、不要违和华服或多余首饰）}。\n"
                "【四视图布局】中性灰色无缝渐变影棚背景，低反射灰色地面。画面左侧约一半为同一人物的大幅正面肖像特写，"
                "展示头发、面部、肩颈与上胸，正脸端正，头顶留白，双眼看向镜头。右侧依次并列该人物正面全身、标准侧面全身、背面全身，"
                "三个人物高度一致，头顶和脚底对齐，完整露出鞋底。自然直立，肩背舒展，双臂自然下垂，双手放松。\n"
                "【身份锁定】四个视图必须是同一个人，五官、脸型、发型长度、发际线、年龄、肤色、身高体型、衣领、衣袖、裤缝、鞋履及饰品一致。"
                "脸部清晰、眼神有生命力、唇部自然闭合；不额外添加未设定的耳饰和妆容，不改变角色阶层与时代，不把普通角色设计成脱离设定的高定模特。"
                "同一角色的不同年龄或换装版本只共享眉眼骨相，年龄痕迹与对应服装必须明确区分。\n"
                "【材质与灯光】前上方大面积柔和主光，侧后方克制轮廓光，保留眼窝、鼻侧、下颌和衣褶的立体阴影。"
                "皮肤冷暖细腻，眼球湿润反光，头发不结块，深色衣物层次清楚，浅色衣物不曝。85mm人像视角，无文字、无水印、无边框。"
            ),
            "scene": (
                "{RATIO_LABEL}影视环境设定图。高精度3D半写实国漫美术渲染，立体三维建模体积感，真实物理材质与细腻表面纹理，"
                "克制电影布光与自然环境光遮蔽；不是真人实拍摄影，不是二维平涂，不是塑料玩具场景。\n"
                "{时代与具体地点，核心空间方位锚点（明确左右墙、门窗、出入口、主要陈设相对位置），地面与墙面材质及使用痕迹，"
                "时间段、光线照射方向与色温（如清晨5200K斜射日光或夜间冷暖反差），镜头取景朝向与后期叠字留白区}。\n"
                "空间关系必须清晰，前景、中景、后景分层；固定物位置明确，材料真实，有生活使用痕迹，不夸张破败。"
                "仅生成空环境，完全没有人、脸、手、剪影或人形海报。以适度广角展示环境供后续近景取景参考，禁止鱼眼和倾斜地平线。"
                "只使用描述时代的建筑与陈设，不添加品牌、可读招牌、字幕、水印、边框。光线方向和色温明确，不添加无来源霓虹。"
            ),
            "propMultiView": (
                "{RATIO_LABEL}影视道具设定图。高精度3D半写实国漫美术渲染，立体三维建模体积感，真实物理材质与细腻表面纹理，"
                "克制电影布光与自然环境光遮蔽；不是真人实拍摄影，不是二维平涂，不是塑料玩具场景。\n"
                "单镜头居中完整展示这一件{道具名称、准确造型轮廓、时代质感、色彩材质、关键部件结构、日常磨损痕迹或包浆细节，"
                "明确禁用元素（如通体无品牌无文字无多余配件）}。\n"
                "中性灰色无缝影棚背景、低反射浅灰地面或桌面，唯一主体摆放在画面正中央并采用最清晰的三分之四斜侧/斜俯单视角完整入镜，"
                "四周留白均衡、完整展示边缘不裁切。画面中总共只有这1件完整道具，严禁分屏、多视图、多角度拼贴、局部特写切块或重复陈列多个物件。"
                "真实生活尺度，没有人物、手、脸或身体，没有品牌、随机文字、水印与装饰边框。材质清晰但不磨皮过曝，柔和主光和细微轮廓光。"
            ),
            "propSingleView": (
                "{RATIO_LABEL}影视道具设定图。高精度3D半写实国漫美术渲染，立体三维建模体积感，真实物理材质与细腻表面纹理，"
                "克制电影布光与自然环境光遮蔽；不是真人实拍摄影，不是二维平涂，不是塑料玩具场景。\n"
                "中性灰色无缝影棚桌面斜俯特写，清晰错开平放着恰好{精确数量与物件名称，逐一交代每件的摆放方位、材质纹理、折痕或大小差异，"
                "确保一眼可数清数量}。画面中总共只有{重申精确数量与清单}。\n"
                "灰色无缝影棚背景、低反射灰色桌面，单镜头居中完整构图，严禁分屏或多视角重复陈列道具，严格保持描述中的精确数量，"
                "完整展示边缘不裁切。真实生活尺度，没有人物、手、脸或身体，没有品牌、随机文字、水印与装饰边框。材质清晰但不磨皮过曝，柔和主光和细微轮廓光。"
            ),
            "video": _build_video_template(
                style_en=(
                    "High-precision 3D semi-realistic Chinese donghua, refined BJD-inspired sculpted facial geometry, "
                    "soft controlled subsurface skin shading, dimensional individual hair strands, tactile fabric weave "
                    "and restrained cinematic lighting. This is stylized three-dimensional animation rather than "
                    "live-action photography, flat anime, a toy commercial or chibi animation."
                ),
                camera_style_en=(
                    "The dominant composition is a {close-up / medium close-up / extreme close-up} with a natural "
                    "Choose lens and framing for this shot's narrative purpose rather than forcing a portrait close-up."
                ),
                motion_style_en=(
                    "Use a specific stimulus-driven expression change and a clearly named eyeline target; keep cloth/hair weight "
                    "physically grounded without rubbery morphing."
                ),
                sound_hint_en=(
                    "A stable close room tone or natural outdoor ambient bed matching <Subject 2>, soft cloth and "
                    "prop contact sounds synchronized to the visible action. Background figures never speak intelligible words."
                ),
            ),
        },
        "negativeExtra": {
            "characters": "额外耳饰，浓妆，高定模特化偏离设定，跨年龄混脸",
            "scenes": "人物，人影，群演，手，脸，拥挤人群，墙面海报，宣传画，人物肖像，招牌文字",
            "props": "手持，人脸，人物，分屏，多视图，多角度拼贴，局部特写切块，复制成大量道具，重复多个物件，多余悬浮零件，品牌商标",
        },
        "notes": [
            "角色四视图固定采用 16:9 横屏（左半大幅正面特写 + 右半正/侧/背全身对齐），与工作台字符默认比例一致。",
            "道具设定图统一采用单镜头居中完整展示（严禁分屏、多视图、局部特写切块或重复陈列），成对/多件道具配合精确数量锁定，避免视频模型误生成多个或残缺道具。",
            "视频分镜严格沿用 MiniMax H3 Ref2VA 六段英文结构 + 中文 <d>[Chinese] ...</d> 对白；首镜独立起镜，同场连镜开启上一镜尾帧锁（MiniMaxH3AddGuide frame_idx=0），跨时空采用前景全遮挡后再显露新时空。",
            "每段 non_diegetic_music 保持 N/A，避免逐段生成互相打架的配乐；字幕、日期、数字与片名留待后期叠加。",
        ],
    },
    {
        "id": "anime-2d",
        "name": "日式二维动画",
        "tagline": "剧场版赛璐璐质感 · 干净手绘线稿 · 通透光影空气感 · 角色设定表 + H3 二维动态分镜",
        "sourceNote": "针对 Qwen Image 2.1 与 MiniMax H3 调优的剧场版日式二维动画全套通用提示词。",
        "aliases": [
            "日式二维动画",
            "日式二维",
            "日漫",
            "二次元",
            "2D动画",
            "二维动画",
            "赛璐璐",
        ],
        "styleZh": (
            "高品质剧场版日式二维赛璐璐动画设定，利落干净的手绘精细线稿，通透明快的二阶至三阶赛璐璐明暗分层，"
            "清透色彩与柔和边缘光晕，细腻日系眉眼与清晰发束轮廓；不是3D建模渲染，不是真人摄影，不是厚涂油画，不是Q版大头娃娃。"
        ),
        "styleZhEnv": (
            "高品质剧场版日式二维动画背景美术（手绘水彩与数字赛璐璐厚画结合），精致建筑透视与清透空气透视，"
            "通透明快的阳光光斑与细腻云层层次，色彩和谐干净；不是3D建模渲染，不是真人照片，不是杂乱涂鸦。"
        ),
        "styleEn": (
            "High-budget theatrical Japanese 2D cel animation, crisp clean hand-drawn linework, clear two-to-three-tone "
            "cel shading, luminous atmospheric rim light and subtle filmic bloom, expressive anime facial acting and "
            "fluid hand-animated hair and fabric follow-through. This is theatrical 2D Japanese animation rather than "
            "3D CGI rendering, live-action photography, photorealistic skin pores or chibi caricature."
        ),
        "negativeBase": (
            "3D渲染，CGI建模，真人摄影，真实皮肤毛孔，厚涂油画，蜡像质感，塑料反光，粗黑脏线，杂乱草稿线，崩坏五官，"
            "大小眼，歪嘴，夸张Q版大头，身材比例失衡，人物身份混淆，发色服装前后不一致，额外人物，重复人物，多余手指，"
            "手指畸形，裁切头顶，裁切鞋底，水印，字幕，设定表文字标注，箭头尺寸线，装饰边框，无法辨认的随机文字。"
        ),
        "templates": {
            "character": (
                "16:9横版日式二维动画角色四视图制作设定表。高品质剧场版日式二维赛璐璐动画设定，利落干净的手绘精细线稿，"
                "通透明快的二阶至三阶赛璐璐明暗分层，清透色彩与柔和边缘光晕，细腻日系眉眼与清晰发束轮廓；不是3D建模渲染，不是真人摄影，不是厚涂油画，不是Q版大头娃娃。\n"
                "【角色与设定】{年龄、身份与作品世界观、身高与修长日漫比例（约七头半至八头身）。脸型、日系瞳色与高光形态、眉眼弧度、"
                "呆毛或刘海分束、发色与渐变层次。上装、下装、鞋袜与随身配饰的清晰色块分区、领结/拉链/褶皱结构与主辅配色。人物性格气质与禁用项}。\n"
                "【四视图布局】干净浅灰白色无缝动画设定底板，无网格线与文字标注。画面左侧约一半为同一人物的大幅正面半身肖像特写，"
                "完整展示发型轮廓、面部五官、肩颈与领口细节，正脸端正，头顶留白，双眼清澈直视镜头。右侧依次并列同一人物正面全身、"
                "标准侧面全身、背面全身，三个人物高度严格统一，头顶与脚底水平对齐，完整露出鞋底。自然直立，双臂自然垂落，手指干净放松。\n"
                "【作画一致锁】四个视图必须是同一角色，瞳色、发色、刘海走向、发尾长度、五官比例、服装色块边界、纽扣配饰与鞋履完全一致。"
                "线稿粗细均匀干净，赛璐璐阴影边界明确不脏不灰，嘴唇自然闭合，不额外增加设定外发饰或武器。\n"
                "【光影与上色】清透柔和的正面主光配合轻盈的发梢与肩线暖白边缘光，暗部带通透冷紫或浅蓝环境反光（不发黑发脏）。"
                "纯平面剧场版赛璐璐质感，无3D体积噪点，无设定表文字、色卡方块、水印与边框。"
            ),
            "scene": (
                "{RATIO_LABEL}日式二维动画背景美术设定图。高品质剧场版日式二维动画背景美术（手绘水彩与数字赛璐璐厚画结合），"
                "精致建筑透视与清透空气透视，通透明快的阳光光斑与细腻云层层次，色彩和谐干净；不是3D建模渲染，不是真人照片，不是杂乱涂鸦。\n"
                "{时代与地点，建筑与室内外核心布局（明确左右门窗、走廊、树木或街道走向等固定空间锚点），道具陈设与色彩基调，"
                "天气与时段光影（如放学后金橘斜阳、清晨通透晴空或梅雨微蓝冷光），镜头构图朝向}。\n"
                "前景、中景、远景空间层次分明，两点或一点透视工整准确，严禁鱼眼畸变与倾斜地平线。纯粹无人空景，画面中绝对没有任何人物、"
                "背影、剪影、手部或人形立牌。不生成可读店招汉字/日文假名、品牌商标、字幕、水印与画框边框，光影方向统一明确。"
            ),
            "propMultiView": (
                "{RATIO_LABEL}日式二维动画道具设定图。高品质剧场版日式二维赛璐璐动画设定，利落干净的手绘精细线稿，"
                "通透明快的二阶至三阶赛璐璐明暗分层与清晰色块边界；不是3D建模渲染，不是真人照片，不是写实厚涂。\n"
                "单镜头居中完整展示这一件{道具名称、准确轮廓造型、配色方案、金属/木质/纸张/布料的赛璐璐高光与质感表现、细节结构与使用痕迹，无文字无logo}。\n"
                "干净浅灰白色无缝设定底板，唯一主体位于画面正中央，以清晰的三分之四斜侧/斜俯单视角完整入镜、四周留白不裁切。"
                "画面中总共只有这1件完整道具，严禁分屏、多视图、多角度拼贴、局部特写切块或重复陈列。真实道具比例，没有人物、手或身体，无标注文字、箭头、水印与边框。"
            ),
            "propSingleView": (
                "{RATIO_LABEL}日式二维动画道具设定图。高品质剧场版日式二维赛璐璐动画设定，利落干净的手绘精细线稿，"
                "通透明快的二阶至三阶赛璐璐明暗分层与清晰色块边界；不是3D建模渲染，不是真人照片，不是写实厚涂。\n"
                "干净浅灰白色桌面斜俯单镜头居中构图，清晰错开摆放着恰好{精确数量与物件名称，交代每件外观、配色、折痕与相对位置，"
                "一眼可数清准确数量}。画面中总共只有{重申精确数量与清单}。\n"
                "单镜头完整居中构图，严禁分屏、拼贴或多角度重复陈列道具，严格锁定精确数量，完整展示边缘不裁切。"
                "没有人物、手、脸或身体，没有标注文字、乱码字母、品牌商标、水印与装饰边框。"
            ),
            "video": _build_video_template(
                style_en=(
                    "High-budget theatrical Japanese 2D cel animation, crisp clean hand-drawn linework, clear "
                    "two-to-three-tone cel shading, luminous atmospheric rim light and subtle filmic bloom, expressive "
                    "anime facial acting and fluid hand-animated hair and fabric follow-through. This is theatrical 2D "
                    "Japanese animation rather than 3D CGI rendering, live-action photography, photorealistic skin pores "
                    "or chibi caricature."
                ),
                camera_style_en=(
                    "The dominant composition is a theatrical anime {close-up / medium close-up / bust shot} "
                    "with clean multi-plane parallax and crisp cel-layer separation."
                ),
                motion_style_en=(
                    "Animate clean 2D key-pose arcs with natural blinking, subtle wind-blown hair strands and "
                    "crisp cel shadow shifts; avoid off-model facial warping or 3D shading drift."
                ),
                sound_hint_en=(
                    "Clean anime ambient bed matching <Subject 2> (distant cicadas, gentle breeze, quiet room tone) "
                    "with crisp foley synchronized to visible cloth, footsteps or prop interaction. No stray background speech."
                ),
            ),
        },
        "negativeExtra": {
            "characters": "色卡块，文字注释，日文标注，英文标签，草稿辅助线，Q版小人，3D高光皮肤",
            "scenes": "人物，行人，背影，剪影，动漫角色，可读日文招牌，乱码看板，3D渲染光泽",
            "props": "手持，人手，人物，多份复制，设定表文字标签，3D照片写实反光",
        },
        "notes": [
            "日式二维动画极易在设定图中自动生成「色卡方块、日文/英文标签、尺寸线」，正反向提示词都已明确封禁。",
            "视频生成时强调 'clean two-to-three-tone cel shading' 与 'avoid 3D shading drift'，防止 MiniMax H3 画面中途滑向 3D 渲染。",
            "同样支持 16:9 角色四视图、精确数量单镜头道具锁，以及 MiniMax H3 六段式连镜尾帧衔接。",
        ],
    },
    {
        "id": "cinematic-live",
        "name": "电影写实",
        "tagline": "院线级35mm实拍质感 · 自然皮肤与光学景深 · 选角定妆四视图 + 电影实拍感 H3 分镜",
        "sourceNote": "面向写实剧集/真人质感短剧的 Qwen Image 2.1 与 MiniMax H3 全套通用提示词。",
        "aliases": [
            "电影写实",
            "真人写实",
            "电影实拍",
            "实拍写实",
            "真人电影",
            "写实风",
        ],
        "styleZh": (
            "院线级电影写实风格，35mm电影镜头摄影质感，真实自然的人体骨相与细腻皮肤肌理（自然毛孔、细微血色与真实纹理，不过度磨皮），"
            "真实织物垂坠与自然生活磨损，克制电影影棚柔光与细腻胶片质感；不是3D动漫建模，不是BJD人偶，不是二维插画，不是网红塑料磨皮。"
        ),
        "styleZhEnv": (
            "院线级电影实景堪景摄影质感，35mm电影宽银幕光学成像，真实建筑物理材质与岁月生活痕迹，"
            "克制自然的电影级环境光与实用光源色温反差，轻微有机胶片颗粒；不是3D游戏引擎渲染，不是动漫背景，不是过度HDR旅游照。"
        ),
        "styleEn": (
            "Feature-film live-action cinematic realism, 35mm cinema camera photography with subtle organic film grain, "
            "authentic human anatomy, natural skin texture and restrained micro-expressions, physically accurate wardrobe "
            "folds and lived-in material patina, motivated practical cinematic lighting and shallow optical depth of field. "
            "This is grounded live-action cinema rather than 3D animation, anime, BJD dolls, glossy CGI or airbrushed visuals."
        ),
        "negativeBase": (
            "3D动漫，CG建模，BJD人偶，二维动画，插画，赛璐璐，油画，塑料皮肤，过度磨皮美颜，网红滤镜，蜡像僵硬感，"
            "廉价影楼打光，无来源霓虹光，过度HDR过饱和，人物身份混淆，换脸，服装走样，额外人物，重复人物，多余肢体，"
            "融合手指，手指畸形，裁切头顶，裁切鞋底，广角畸变，水印，字幕，相机参数边框，无法辨认的随机文字。"
        ),
        "templates": {
            "character": (
                "16:9横版电影选角与定妆四视图参考。院线级电影写实风格，35mm电影镜头摄影质感，真实自然的人体骨相与细腻皮肤肌理"
                "（自然毛孔、细微血色与真实纹理，不过度磨皮），真实织物垂坠与自然生活磨损，克制电影影棚柔光与细腻胶片质感；"
                "不是3D动漫建模，不是BJD人偶，不是二维插画，不是网红塑料磨皮。\n"
                "【演员与定妆】{精确年龄、时代职业身份、真实身高体态与普通人自然头身比例。脸部骨相、肤色质感、眉眼特征、岁月细纹或胡茬、"
                "真实发质与发型。符合时代阶层的真实服装材质、剪裁版型、洗旧与褶皱细节、鞋履与极简生活配饰。人物气场与禁止项}。\n"
                "【四视图布局】中性深灰至中灰无缝影棚背景布，低反射哑光影棚地面。画面左侧约一半为同一人物的85mm电影人像正面特写，"
                "展示完整发型、真实面部皮肤纹理、肩颈与衣领，正脸端正直视镜头，头顶留白。右侧依次并列同一人物正面全身、标准侧面全身、"
                "背面全身，三个人物身高严格一致，头顶与脚底对齐，完整露出鞋底。自然松弛直立，双臂自然垂放。\n"
                "【选角与定妆锁定】四个视图必须是同一位演员，五官、骨相、年龄感、肤色、发际线、发型长度、服装剪裁、衣褶材质与鞋履完全一致。"
                "眼神真实有呼吸感，嘴唇自然闭合；不加多余浓妆、耳饰或名牌logo，严格符合角色真实社会阶层与时代。\n"
                "【摄影与布光】电影柔光箱前上方主光配克制侧逆轮廓光，保留面部真实立体明暗过渡与织物细节，高光不过曝、暗部不死黑。"
                "85mm定焦光学观感，无任何片场标牌、文字、水印与边框。"
            ),
            "scene": (
                "{RATIO_LABEL}电影实景堪景空镜参考图。院线级电影实景堪景摄影质感，35mm电影宽银幕光学成像，真实建筑物理材质与岁月生活痕迹，"
                "克制自然的电影级环境光与实用光源色温反差，轻微有机胶片颗粒；不是3D游戏引擎渲染，不是动漫背景，不是过度HDR旅游照。\n"
                "{精确年代与地理环境，室内或室外完整空间动线（明确左右门窗、墙面、家具或道路相对方位），墙漆/木料/水泥/玻璃等真实材质与磨损，"
                "具体时间段与光源方向（如5200K自然窗光、3200K室内实用钨丝灯或阴天漫射光），镜头高度与取景朝向}。\n"
                "前景、中景、后景纵深清晰，固定物体位置明确，符合真实物理尺度与生活气息，不刻意破败也不像样板间。"
                "完全无人空镜，画面内严禁出现任何人、群演、工作人员、手、脸、反光人影或人形海报。采用28mm至35mm电影镜头自然透视，"
                "禁止鱼眼变形和倾斜地平线。不出现现代错代品牌、可读招牌、字幕、水印与画幅黑边。"
            ),
            "propMultiView": (
                "{RATIO_LABEL}电影道具部门定妆设定照。院线级电影写实摄影质感，真实物理材质与细腻使用磨损，"
                "中性柔光布光与自然光学微距锐度；不是3D渲染图，不是二维插画，不是电商白底抠图广告。\n"
                "单镜头居中完整展示这一件{道具名称、精确年代特征、真实尺寸比例、表面材质（金属氧化、纸张纤维、棉布起球、木纹划痕等）、结构部件与禁用品牌字样}。\n"
                "中性灰色无缝哑光影棚桌面，唯一主体摆放在画面正中央，采用清晰的三分之四斜侧/斜俯单视角完整入镜、四周留白不裁切。"
                "画面中总共只有这1件完整道具，严禁分屏、多视图、多角度拼贴、局部特写切块或重复陈列。绝不出现人手、人物、品牌商标、乱码文字、水印与边框。"
            ),
            "propSingleView": (
                "{RATIO_LABEL}电影道具部门定妆设定照。院线级电影写实摄影质感，真实物理材质与细腻使用磨损，"
                "中性柔光布光与自然光学锐度；不是3D渲染图，不是二维插画，不是电商广告图。\n"
                "中性灰色无缝哑光影棚桌面斜俯单镜头特写，清晰错开摆放着恰好{精确数量与道具名称，说明每件材质纹理、折痕磨损与相对间距，"
                "确保数量一目了然}。画面中总共只有{重申精确数量与清单}。\n"
                "单镜头居中完整构图，严禁分屏或多视角重复陈列道具，严格保持精确数量，完整展示边缘不裁切。"
                "真实生活尺度，没有任何人手、人脸或身体，没有品牌商标、随机乱码文字、水印与装饰边框。"
            ),
            "video": _build_video_template(
                style_en=(
                    "Feature-film live-action cinematic realism, 35mm cinema camera photography with subtle organic "
                    "film grain, authentic human anatomy, natural skin texture and restrained micro-expressions, "
                    "physically accurate wardrobe folds and lived-in material patina, motivated practical cinematic "
                    "lighting and shallow optical depth of field. This is grounded live-action cinema rather than "
                    "3D animation, anime, BJD dolls, glossy CGI or airbrushed visuals."
                ),
                camera_style_en=(
                    "The dominant composition is a grounded live-action cinema {close-up / medium close-up / over-the-shoulder} "
                    "captured with natural 35-to-85mm cinema optics, gentle realistic breathing of a dolly or handheld camera, "
                    "and authentic shallow depth of field."
                ),
                motion_style_en=(
                    "Favor understated real-actor micro-expressions, believable weight shifts, natural eye blinks and "
                    "unhurried physical timing rather than theatrical exaggeration."
                ),
                sound_hint_en=(
                    "Authentic production-sound room tone or location ambience matching <Subject 2>, natural footsteps, "
                    "cloth rustle and realistic foley timed precisely to physical contact. No unprompted crowd chatter."
                ),
            ),
        },
        "negativeExtra": {
            "characters": "动漫脸，磨皮失真，精致人偶五官，影楼假花背景，场记板，选角编号牌",
            "scenes": "行人，群演，剧组器材，灯架，摄影机反光，人物肖像海报，现代广告牌文字",
            "props": "人手拿持，商业广告反光底座，价格标签，品牌LOGO，多余复制物件",
        },
        "notes": [
            "电影写实风格强调「真实自然皮肤肌理、实用光源色温、生活磨损与 35mm 光学景深」，避免滑向 3D 塑料磨皮感或过度 HDR 电商照。",
            "角色四视图采用选角定妆照思路，严格抑制不合年代/阶层的网红妆容与高定服装。",
            "视频分镜用真实电影调度语言（dolly / rack focus / subtle handheld breath）配合 MiniMax H3 六段式结构与尾帧衔接。",
        ],
    },
    {
        "id": "ink-guofeng",
        "name": "水墨国风",
        "tagline": "新中式工笔水墨 · 东方矿物质色 · 宣纸留白气韵 · 国风四视图 + 东方意境 H3 分镜",
        "sourceNote": "针对东方古风/武侠/志怪/历史漫剧调优的 Qwen Image 2.1 与 MiniMax H3 水墨国风全套通用提示词。",
        "aliases": [
            "水墨国风",
            "国风水墨",
            "新中式水墨",
            "水墨动画",
            "工笔水墨",
            "古风水墨",
        ],
        "styleZh": (
            "高精度新中式水墨国风动画设定，融合传统工笔重彩的细腻线条与写意水墨的浓淡晕染层次，微细宣纸绢本肌理与东方克制留白意境，"
            "低饱和传统矿物质色系（墨黑、黛青、月白、赭石、克制朱砂点缀），衣袂垂坠飘逸而结构准确，东方含蓄光影气韵；"
            "不是西方油画厚涂，不是日系赛璐璐塑料高光，不是现代3D塑料建模，不是真人摄影。"
        ),
        "styleZhEnv": (
            "高精度新中式水墨国风山水与建筑美术设定，融合传统青绿山水/工笔界画结构与写意泼墨烟岚层次，"
            "温润宣纸绢本微肌理与克制留白，东方传统矿物质色调与含蓄漫射光影；不是3D游戏塑料贴图，不是真人实拍，不是西方油画。"
        ),
        "styleEn": (
            "Refined modern Chinese ink-wash and gongbi-inspired donghua animation, delicate expressive brush-ink "
            "linework balanced with layered mineral-pigment washes, subtle Xuan-paper grain and poetic negative space, "
            "restrained traditional Chinese palette (ink black, indigo, moon white, muted ochre and sparing cinnabar "
            "accents), fluid ink-edged cloth and hair movement with serene Eastern atmospheric lighting. This is "
            "artistic Chinese ink-wash animation rather than live-action photography, glossy 3D plastic CGI, "
            "Western oil painting or neon cyberpunk."
        ),
        "negativeBase": (
            "真人摄影，现代3D塑料建模，油腻CG高光，日系赛璐璐大眼，西方油画厚涂，现代霓虹赛博光效，廉价页游发光特效，"
            "现代服饰元素，人物身份混淆，五官崩坏，发髻散乱错位，衣领交领方向混乱，额外人物，重复人物，多余肢体，"
            "融合手指，手指畸形，裁切头顶，裁切鞋履，题字落款，红色印章，书法文字，水印，字幕，装饰花边画框，乱码汉字。"
        ),
        "templates": {
            "character": (
                "16:9横版水墨国风角色四视图制作设定。高精度新中式水墨国风动画设定，融合传统工笔重彩的细腻线条与写意水墨的浓淡晕染层次，"
                "微细宣纸绢本肌理与东方克制留白意境，低饱和传统矿物质色系（墨黑、黛青、月白、赭石、克制朱砂点缀），衣袂垂坠飘逸而结构准确，"
                "东方含蓄光影气韵；不是西方油画厚涂，不是日系赛璐璐塑料高光，不是现代3D塑料建模，不是真人摄影。\n"
                "【角色与时代】{朝代或架空东方背景、年龄、身份阶层、身高与修长清雅比例。东方骨相脸型、眉眼丹凤或杏眼特征、神韵气质、"
                "束发/发冠/发髻/披发形态与发丝墨韵层次。交领右衽/圆领袍/襦裙/劲装等准确传统衣制层叠、织锦暗纹或素麻材质、腰带玉佩与靴履，"
                "明确禁用项（如不要多余发光特效、不要西式铠甲或现代元素）}。\n"
                "【四视图布局】温润浅月白至淡素灰宣纸质感无缝背景，低反射浅素地面。画面左侧约一半为同一人物的大幅正面肖像特写，"
                "细腻工笔呈现发髻发丝、眉眼五官、肩颈与衣领叠层，正脸端正，头顶留白，眼神沉静看向镜头。右侧依次并列同一人物正面全身、"
                "标准侧面全身、背面全身，三个人物高度严格统一，头顶与脚底对齐，完整露出靴履鞋底。身姿端正舒展，双臂自然垂落，宽袖/窄袖结构清晰。\n"
                "【形制与身份锁定】四个视图必须是同一人物，五官、发冠发髻、交领方向、衣袖形制、腰带系法、下摆层次、配饰与靴履完全一致。"
                "墨线细腻清晰，晕染收放有度不糊成一团，嘴唇自然闭合，不随意增减发簪玉饰。\n"
                "【墨韵与光影】柔和东方天光自前上方漫射，侧后方以淡墨晕染与温润月白轮廓光分离发丝与衣袂。暗部层次清润透气不死黑，"
                "保留工笔细节与宣纸微纹理。无任何题诗书法、红色印章、文字、水印与卷轴边框。"
            ),
            "scene": (
                "{RATIO_LABEL}水墨国风影视环境设定图。高精度新中式水墨国风山水与建筑美术设定，融合传统青绿山水/工笔界画结构与写意泼墨烟岚层次，"
                "温润宣纸绢本微肌理与克制留白，东方传统矿物质色调与含蓄漫射光影；不是3D游戏塑料贴图，不是真人实拍，不是西方油画。\n"
                "{时代与地点（如竹林古道、徽派庭院、雨夜客栈、山巅石亭等），明确前中后景与三远空间布局（左右廊柱、门扉、山石、水面或石阶方位），"
                "建筑木石砖瓦与植被笔墨质感，时辰与天光烟岚方向，镜头取景朝向}。\n"
                "空间层次清晰，前景笔墨凝重、中景结构工整、远景水墨淡远留白，透视自然稳重，严禁鱼眼和倾斜地平线。"
                "纯粹无人空景，绝对没有任何人物、隐士、船夫、背影、手部或人形雕像画轴。绝不生成匾额可读汉字、对联文字、书法题跋、红色印章、水印与画卷边框。"
            ),
            "propMultiView": (
                "{RATIO_LABEL}水墨国风影视道具设定图。高精度新中式水墨国风动画设定，融合传统工笔细腻勾线与矿物质色淡雅晕染，"
                "宣纸微肌理与温润含蓄光影；不是现代3D塑料渲染，不是真人照片，不是西方奇幻游戏发光装备。\n"
                "单镜头居中完整展示这一件{器物名称、准确形制与年代工艺（青铜、古玉、素瓷、竹木、铁器、丝帛等）、尺寸比例、纹饰克制细节与岁月包浆磨损，无文字无印章}。\n"
                "浅素宣纸质感无缝背景与浅灰地面，唯一主体摆放在画面正中央，以清晰的三分之四斜侧/斜俯单视角完整入镜、四周留白不裁切。"
                "画面中总共只有这1件完整器物，严禁分屏、多视图、多角度拼贴、局部切块或重复陈列。没有人物、手或身体，无书法题字、印章、水印与边框。"
            ),
            "propSingleView": (
                "{RATIO_LABEL}水墨国风影视道具设定图。高精度新中式水墨国风动画设定，融合传统工笔细腻勾线与矿物质色淡雅晕染，"
                "宣纸微肌理与温润含蓄光影；不是现代3D塑料渲染，不是真人照片，不是西方奇幻游戏发光装备。\n"
                "浅素宣纸质感桌面斜俯单镜头构图，清晰错开摆放着恰好{精确数量与器物名称，交代每件材质包浆、造型差异与相对间距，"
                "确保一眼可数清准确数量}。画面中总共只有{重申精确数量与清单}。\n"
                "单镜头居中完整构图，严禁分屏或多视角重复陈列，严格保持精确数量，完整展示边缘不裁切。"
                "没有人手、人物或身体，没有题字、印章、乱码汉字、水印与装饰边框。"
            ),
            "video": _build_video_template(
                style_en=(
                    "Refined modern Chinese ink-wash and gongbi-inspired donghua animation, delicate expressive "
                    "brush-ink linework balanced with layered mineral-pigment washes, subtle Xuan-paper grain and "
                    "poetic negative space, restrained traditional Chinese palette (ink black, indigo, moon white, "
                    "muted ochre and sparing cinnabar accents), fluid ink-edged cloth and hair movement with serene "
                    "Eastern atmospheric lighting. This is artistic Chinese ink-wash animation rather than live-action "
                    "photography, glossy 3D plastic CGI, Western oil painting or neon cyberpunk."
                ),
                camera_style_en=(
                    "The dominant composition is a poetic scroll-inspired {close-up / medium close-up / measured tracking shot} "
                    "with unhurried brushwork depth and gentle foreground-to-background ink-mist separation."
                ),
                motion_style_en=(
                    "Move garments, sleeves, hair and drifting mist with graceful traditional weight and soft ink-wash "
                    "trails while keeping facial brushwork, collar overlap and prop geometry crisp and stable."
                ),
                sound_hint_en=(
                    "Restrained atmospheric ambience matching <Subject 2> (wind through bamboo or pines, soft rain on "
                    "tiled eaves, gentle silk sleeve rustle, subtle wooden or ceramic contact). No unprompted crowd voices."
                ),
            ),
        },
        "negativeExtra": {
            "characters": "书法题字，红色印章，画卷装裱边框，现代拉链扣件，西式蕾丝，荧光特效",
            "scenes": "人物，行者，船夫，题诗落款，红色印章，匾额乱码文字，对联文字，画轴装裱边",
            "props": "人手，人物，发光魔幻粒子，题字落款，红色印章，多份重复陈列",
        },
        "notes": [
            "水墨国风在生图时最容易自动冒出「书法题诗、红色印章、卷轴装裱边、匾额乱码汉字」，正反向模板已双重封禁。",
            "角色四视图额外锁定「交领方向、发髻发冠与衣袖形制」，防止侧面/背面视图出现左右交领反转。",
            "视频分镜保持墨韵飘动与画面干净留白，依然遵循 MiniMax H3 六段式规范，且 non_diegetic_music 设为 N/A（古琴/箫等连续配乐留后期统一铺轨）。",
        ],
    },
    {
        "id": "music-video",
        "name": "MV 视觉风格",
        "tagline": "电影感音乐录影带美学 · 强氛围逆光与情绪色彩 · 造型定妆四视图 + 节奏感 H3 MV 分镜",
        "sourceNote": "面向歌曲 MV、音乐剧情短片与情绪氛围向作品的 Qwen Image 2.1 与 MiniMax H3 通用提示词体系。",
        "aliases": [
            "MV 视觉风格",
            "MV视觉风格",
            "MV风格",
            "MV",
            "音乐MV",
            "音乐录影带",
            "情绪MV",
            "音乐视觉",
        ],
        "styleZh": (
            "电影感概念音乐录影带（MV）视觉风格，高级情绪化色彩分级与通透电影胶片质感，富有呼吸感的逆光轮廓光、"
            "柔和体积光晕与空气薄雾层次，精致真实但带有审美提炼的人物面部光影，高级质感造型面料与灵动发丝层次；"
            "不是呆板证件照，不是廉价网红强磨皮，不是平淡新闻纪实打光，不是杂乱涂鸦或低清卡拉OK画面。"
        ),
        "styleZhEnv": (
            "电影感概念音乐录影带（MV）美术置景与空镜美学，强烈的冷暖情绪色对比或黄昏/雨夜/舞台氛围光，"
            "通透体积光束、柔和光学散景与镜面/水面倒影层次，细腻电影胶片微颗粒与极简高级构图；"
            "不是平淡写实监控画面，不是廉价游乐场乱色霓虹，不是杂乱广告牌街景。"
        ),
        "styleEn": (
            "High-concept cinematic music video aesthetic, expressive filmic color grading with subtle organic grain, "
            "atmospheric volumetric backlight and delicate luminous rim glow, tactile wardrobe and hair movement, "
            "rich optical bokeh and poetic emotional pacing. This is an artistic cinematic music-video film rather "
            "than a flat documentary, harsh TV broadcast, static slideshow or text-heavy karaoke visual."
        ),
        "negativeBase": (
            "证件照呆板构图，平淡白开水打光，过曝死白，廉价KTV激光乱射，过度磨皮塑料网红脸，僵硬站桩姿势，"
            "杂乱商业广告牌，人物身份混淆，换脸，发型漂移，服装结构不一致，额外人物，重复人物，多余肢体，"
            "融合手指，手指畸形，裁切头顶，裁切鞋底，错乱透视，卡拉OK字幕，歌词叠字，水印，装饰边框，无法辨认的随机文字。"
        ),
        "templates": {
            "character": (
                "16:9横版MV主演出镜造型四视图设定。电影感概念音乐录影带（MV）视觉风格，高级情绪化色彩分级与通透电影胶片质感，"
                "富有呼吸感的逆光轮廓光、柔和体积光晕与空气薄雾层次，精致真实但带有审美提炼的人物面部光影，高级质感造型面料与灵动发丝层次；"
                "不是呆板证件照，不是廉价网红强磨皮，不是平淡新闻纪实打光，不是杂乱涂鸦或低清卡拉OK画面。\n"
                "【艺人／主角造型】{年龄、MV角色定位（如主唱、乐手、情绪剧情主角）、身高与修长上镜比例。五官特征、眼神情绪基调、"
                "自然发质与发丝空气感层次。整套MV造型服装（如廓形大衣、飘逸丝质衬衫、复古机车皮衣、做旧牛仔、轻纱礼服或极简舞台套装）的"
                "精确配色、垂坠面料纹理与克制金属配饰。明确禁用元素（如不要品牌logo、不要浮夸多余饰品）}。\n"
                "【四视图布局】深中灰至炭灰柔和渐变电影影棚无缝背景，低反射哑光影棚地面。画面左侧约一半为同一人物的85mm电影人像正面特写，"
                "完整呈现发型发丝、面部立体光影、眼眸情绪、肩颈与衣领质感，正脸端正，头顶留白，目光自然看向镜头。右侧依次并列同一人物正面全身、"
                "标准侧面全身、背面全身，三个人物高度严格统一，头顶与脚底对齐，完整露出鞋履鞋底。姿态舒展挺拔有镜头气场，双臂自然垂放。\n"
                "【造型与身份锁定】四个视图必须是同一人物，脸型、五官、发色发型长度、妆容深浅、服装剪裁、领口袖口、下摆长度、配饰与鞋履完全一致。"
                "面部清晰有故事感，嘴唇自然闭合，不额外添加设定外麦克风、乐器或装饰文字。\n"
                "【MV影棚布光】前上方柔和电影柔光箱主光塑造面部立体明暗，侧后方加入清透暖金或冷青克制发丝轮廓光，形成高级MV视觉层次；"
                "暗部有质感不死黑，高光通透不溢出。85mm电影定焦观感，无任何歌词、片名、水印与边框。"
            ),
            "scene": (
                "{RATIO_LABEL}音乐MV概念场景空景设定图。电影感概念音乐录影带（MV）美术置景与空镜美学，强烈的冷暖情绪色对比或黄昏/雨夜/舞台氛围光，"
                "通透体积光束、柔和光学散景与镜面/水面倒影层次，细腻电影胶片微颗粒与极简高级构图；"
                "不是平淡写实监控画面，不是廉价游乐场乱色霓虹，不是杂乱广告牌街景。\n"
                "{MV核心场景概念与地点（如日落天台、雨夜反光长街、空旷老剧场聚光灯舞台、海边蓝调时刻公路、风吹白纱的空摄影棚或复古列车车厢），"
                "明确前中后景纵深层次与固定视觉地标方位（左右建筑/灯柱/窗框/舞台灯位），核心色调与主光源方向（如逆光丁达尔光束、冷青夜雨配暖橙路灯），"
                "镜头取景高度与朝向}。\n"
                "空间关系清晰，前景可留虚化光斑或构图引导元素，中景留出可供主角表演走位的开阔空间，后景层次深远通透；禁止鱼眼畸变与无动机倾斜地平线。"
                "纯粹无人空景，绝对没有任何人物、歌手、观众、剪影、手部或人形海报。严禁生成可读歌词、霓虹汉字/英文招牌、品牌logo、水印与黑边。"
            ),
            "propMultiView": (
                "{RATIO_LABEL}音乐MV关键意象道具设定图。电影感概念音乐录影带（MV）视觉风格，精致物理材质反光与柔光胶片质感，"
                "克制电影主光与细腻边缘轮廓光；不是廉价电商白底抠图，不是塑料玩具感。\n"
                "单镜头居中完整展示这一件{MV象征性道具准确造型（如复古电容麦克风、做旧木吉他、黑胶唱片机、老式磁带随身听、透明雨伞等）、"
                "材质细节（拉丝金属、磨损漆面、玻璃折射、旧纸纤维）、时代质感与禁用文字/品牌项}。\n"
                "深中灰无缝哑光影棚桌面，唯一主体位于画面正中央，采用清晰的三分之四斜侧/斜俯单视角完整入镜、四周留白不裁切。"
                "画面中总共只有这1件完整道具，严禁分屏、多视图、多角度拼贴、局部特写切块或重复陈列。没有任何人手、人物、品牌商标、乱码文字、水印与边框。"
            ),
            "propSingleView": (
                "{RATIO_LABEL}音乐MV关键意象道具设定图。电影感概念音乐录影带（MV）视觉风格，精致物理材质反光与柔光胶片质感，"
                "克制电影主光与细腻边缘轮廓光；不是廉价电商白底抠图，不是塑料玩具感。\n"
                "深中灰无缝哑光影棚桌面斜俯单镜头居中特写，清晰错开摆放着恰好{精确数量与意象道具名称，交代每件材质纹理、光线折射与相对间距，"
                "确保一眼可数清准确数量}。画面中总共只有{重申精确数量与清单}。\n"
                "单镜头居中完整构图，严禁分屏或多视角重复陈列道具，严格保持描述中的精确数量，完整展示边缘不裁切。"
                "没有任何人手、人脸或身体，没有品牌商标、歌词文字、随机乱码、水印与装饰边框。"
            ),
            "video": _build_video_template(
                style_en=(
                    "High-concept cinematic music video aesthetic, expressive filmic color grading with subtle organic "
                    "grain, atmospheric volumetric backlight and delicate luminous rim glow, tactile wardrobe and hair "
                    "movement, rich optical bokeh and poetic emotional pacing. This is an artistic cinematic music-video "
                    "film rather than a flat documentary, harsh TV broadcast, static slideshow or text-heavy karaoke visual."
                ),
                camera_style_en=(
                    "The dominant composition is a lyrical music-video {close-up / medium close-up / slow orbital tracking shot} "
                    "with anamorphic 35-to-85mm cinematic depth of field, smooth rhythmic camera choreography (motivated slow "
                    "push-in, floating handheld breath or gentle parallax arc) and luminous backlight bokeh."
                ),
                motion_style_en=(
                    "Synchronize subtle emotional performance, wind-stirred hair or fabric, drifting light particles/rain "
                    "and deliberate gesture phrasing to a steady musical beat without erratic morphing or abrupt speed ramps."
                ),
                sound_hint_en=(
                    "Clean atmospheric ambience matching <Subject 2> (soft wind, distant rain, quiet hall air, gentle "
                    "cloth or instrument contact) kept subtle so it layers cleanly under the master music track in editing. "
                    "No unprompted spoken chatter."
                ),
            ),
        },
        "negativeExtra": {
            "characters": "卡拉OK歌词，演唱字幕，话筒穿模，廉价KTV彩灯，强磨皮美颜，无关品牌logo",
            "scenes": "人物，观众人群，摄影团队，可读霓虹文字，乱码招牌，卡拉OK字幕，舞台LED乱码字",
            "props": "人手拿持，品牌商标，杂乱标签字，廉价塑料高光，多份重复陈列",
        },
        "notes": [
            "MV 视觉风格主打强氛围光影（逆光轮廓光、丁达尔体积光、雨夜/日落冷暖反差与胶片散景），角色四视图采用深中灰渐变棚拍以便压住高光与层次。",
            "视频分镜支持两种核心镜头：1）对口型演唱镜（在发声窗口写入 `<d>[Chinese] 本句歌词</d>`，要求口型贴合演唱节奏与情绪呼吸）；2）纯情绪/意象叙事镜（全程闭口，用眼神、风吹发丝、衣摆与慢推/环绕运镜卡准节拍）。",
            "若后期会对齐用户自己的完整母带歌曲/伴奏剪辑，请保持每段 `non_diegetic_music: N/A` 防止 5 秒片段生成互相冲突的音乐；仅在做独立单镜概念试片时才在 `non_diegetic_music` 中填写曲风、乐器与 BPM。",
            "动态歌词排版与歌名片头一律留待后期合成叠字，画面生成阶段全程禁止卡拉OK文字与乱码字幕。",
        ],
    },
    {
        "id": "custom",
        "name": "自定义风格",
        "tagline": "通用母版框架 · 填入任意自定义画风锚点，即可复用四视图 + 空景 + 道具锁 + H3 六段式",
        "sourceNote": "可适配赛博朋克厚涂、皮克斯3D卡通、美漫硬线条、定格黏土、复古港风胶片等任意自定义风格。",
        "aliases": [
            "自定义风格",
            "自定义",
            "custom",
        ],
        "styleZh": (
            "{自定义视觉风格正向核心描述：明确媒介形态、造型比例、笔触/建模质感、色彩基调与光影气质}；"
            "不是{需要明确排除的 2–3 种容易串味的风格，如：不是廉价平涂，不是塑料磨皮，不是无关画风}。"
        ),
        "styleZhEnv": (
            "{自定义视觉风格环境美术核心描述：明确场景媒介、空间笔触/材质渲染方式、色调与光照氛围}；"
            "不是{需排除的串味画风}。"
        ),
        "styleEn": (
            "{CUSTOM_STYLE_EN: 1-2 English sentences defining medium, character/surface rendering, palette, "
            "and lighting discipline}. This is {TARGET_MEDIUM_EN} rather than {EXCLUDED_STYLES_EN}."
        ),
        "negativeBase": (
            "{自定义需排除的画风词}，人物身份混淆，换脸，发型漂移，服装结构不一致，额外人物，重复人物，多余肢体，"
            "融合手指，手指畸形，裁切头顶，裁切鞋底，错乱透视，水印，字幕，装饰边框，无法辨认的随机文字。"
        ),
        "templates": {
            "character": (
                "16:9横版角色四视图制作设定。{STYLE_ZH}\n"
                "【角色与时代】{年龄、身份与世界观背景、身高与目标头身比例。脸型五官、发型发色、服装款式与材质、"
                "鞋履配饰、气质神态及明确禁用项}。\n"
                "【四视图布局】中性灰色无缝渐变影棚背景，低反射灰色地面。画面左侧约一半为同一人物的大幅正面肖像特写，"
                "展示头发、面部、肩颈与上胸，正脸端正，头顶留白，双眼看向镜头。右侧依次并列该人物正面全身、标准侧面全身、背面全身，"
                "三个人物高度一致，头顶和脚底对齐，完整露出鞋底。自然直立，肩背舒展，双臂自然下垂，双手放松。\n"
                "【身份锁定】四个视图必须是同一个人，五官、脸型、发型长度、发际线、年龄、肤色、身高体型、衣领、衣袖、裤缝、鞋履及饰品完全一致。"
                "脸部清晰、眼神有生命力、唇部自然闭合；不额外添加设定外妆容与饰品，严格保持当前自定义风格统一。\n"
                "【材质与灯光】前上方大面积柔和主光，侧后方克制轮廓光，保留面部结构与衣褶立体层次，亮部不曝、暗部不死黑。"
                "无文字、无水印、无边框。"
            ),
            "scene": (
                "{RATIO_LABEL}影视环境设定图。{STYLE_ZH_ENV}\n"
                "{时代与地点、核心空间方位（左右门窗/出入口/固定地标）、主要陈设与表面材质、时段光线方向与色温、取景朝向}。\n"
                "空间关系必须清晰，前景、中景、后景分层；固定物位置明确，材料与笔触完全统一于当前视觉风格。"
                "仅生成空环境，完全没有人、脸、手、剪影或人形海报。以适度广角展示环境供后续取景参考，禁止鱼眼和倾斜地平线。"
                "不添加无关品牌、可读招牌、字幕、水印、边框。光线方向和色温明确。"
            ),
            "propMultiView": (
                "{RATIO_LABEL}影视道具设定图。{STYLE_ZH_ENV}\n"
                "单镜头居中完整展示这一件{道具名称、准确造型轮廓、风格化材质与细节磨损、色彩与结构特征、禁用项}。\n"
                "灰色无缝影棚背景、低反射地面，唯一主体摆放在画面正中央，以清晰的三分之四斜侧/斜俯单视角完整入镜、四周留白不裁切。"
                "画面中总共只有这1件完整道具，严禁分屏、多视图、多角度拼贴、局部特写切块或重复陈列。没有人物、手、脸或身体，没有品牌、随机文字、水印与边框。"
            ),
            "propSingleView": (
                "{RATIO_LABEL}影视道具设定图。{STYLE_ZH_ENV}\n"
                "中性灰色无缝影棚桌面斜俯特写，清晰错开平放着恰好{精确数量与物件名称，交代每件外观与位置，确保一眼可数清数量}。"
                "画面中总共只有{重申精确数量与清单}。\n"
                "灰色无缝影棚背景、低反射灰色桌面，单镜头居中完整构图，严禁分屏或多视角重复陈列道具，严格保持描述中的精确数量，"
                "完整展示边缘不裁切。没有人物、手、脸或身体，没有品牌、随机文字、水印与装饰边框。"
            ),
            "video": _build_video_template(
                style_en="{STYLE_EN}",
                camera_style_en=(
                    "The dominant composition is a {close-up / medium close-up / wide establishing shot} "
                    "matching the target visual style's natural lens and framing language."
                ),
                motion_style_en=(
                    "Maintain strict visual-style consistency across motion, lighting response, and surface rendering "
                    "without drifting into unrelated styles."
                ),
                sound_hint_en=(
                    "A stable ambient bed matching <Subject 2> with realistic synchronized cloth, movement and prop sounds. "
                    "No unprompted background speech."
                ),
            ),
        },
        "negativeExtra": {
            "characters": "风格漂移，四视图不一致，设定外装饰",
            "scenes": "人物，人影，群演，手，脸，拥挤人群，招牌文字",
            "props": "手持，人脸，人物，复制成大量道具，品牌商标",
        },
        "notes": [
            "创建项目选择「自定义风格」时，可填写自定义风格说明（如“复古港风35mm胶片”或“皮克斯电影级3D卡通”），Agent 会自动将你的画风锚点写入角色、场景、道具和视频提示词。",
            "即使更换为任何小众画风，四视图对齐规则、空景空间锁、精确数量道具锁以及 MiniMax H3 六段式视频连镜结构依然完全适用。",
        ],
    },
]


def _materialize_preset(raw: dict[str, Any], ratio: str = "16:9", custom_style_name: str = "", custom_note: str = "") -> dict[str, Any]:
    preset = copy.deepcopy(raw)
    ratio_label = _ratio_label(ratio)
    style_zh = preset["styleZh"]
    style_zh_env = preset["styleZhEnv"]
    style_en = preset["styleEn"]
    if preset["id"] == "custom":
        label = custom_style_name.strip()
        note = custom_note.strip()
        if label and label not in ("自定义风格", "自定义"):
            detail = f"（{note}）" if note else ""
            style_zh = f"{label}{detail}视觉风格，统一造型语言、材质肌理与克制光影表现，避免偏离既定画风与塑料廉价感。"
            style_zh_env = f"{label}{detail}环境美术渲染，统一笔触材质、空间层次与克制光影表现，避免偏离既定画风。"
            style_en = (
                f"Consistent {label} visual aesthetic{f' ({note})' if note else ''}, unified rendering texture, "
                "coherent color palette and restrained cinematic lighting without drifting into unrelated styles."
            )
            preset["customStyleName"] = label
        elif note:
            style_zh = f"{note}；保持统一造型语言、材质肌理与克制光影表现，避免风格漂移。"
            style_zh_env = f"{note}；环境美术材质与光影完全统一，避免风格漂移。"
            style_en = (
                f"Consistent custom visual style ({note}), unified rendering texture, coherent palette "
                "and restrained lighting without drifting into unrelated styles."
            )
        if note:
            preset["customStyleNote"] = note
    preset["styleZh"] = style_zh
    preset["styleZhEnv"] = style_zh_env
    preset["styleEn"] = style_en
    for key, value in list(preset["templates"].items()):
        preset["templates"][key] = (
            value.replace("{RATIO_LABEL}", ratio_label)
            .replace("{STYLE_ZH_ENV}", style_zh_env)
            .replace("{STYLE_ZH}", style_zh)
            .replace("{STYLE_EN}", style_en)
        )
    preset["negativeTemplates"] = {
        group: preset["negativeBase"] + (f" {extra}。" if extra else "")
        for group, extra in preset["negativeExtra"].items()
    }
    preset["ratio"] = "9:16" if ratio == "9:16" else "16:9"
    preset["h3Timecodes"] = list(H3_TIMECODE_TABLE)
    preset["videoTransitions"] = dict(VIDEO_TRANSITION_RULES)
    preset["videoVocalModes"] = dict(VIDEO_VOCAL_MODES)
    return preset


def list_presets(ratio: str = "16:9") -> list[dict[str, Any]]:
    """Return all 5 selectable visual style presets in UI order."""
    return [_materialize_preset(item, ratio=ratio) for item in _PRESETS]


def resolve_preset(style_name: str | None = None, ratio: str = "16:9", custom_note: str = "") -> dict[str, Any]:
    """Resolve any project styleName (exact, alias, substring, or custom text) to a complete preset."""
    raw_name = (style_name or "").strip()
    if not raw_name:
        return _materialize_preset(_PRESETS[0], ratio=ratio, custom_note=custom_note)
    compact = raw_name.replace(" ", "").lower()
    for item in _PRESETS:
        if item["id"] == compact:
            return _materialize_preset(item, ratio=ratio, custom_note=custom_note)
        for alias in item["aliases"]:
            alias_compact = alias.replace(" ", "").lower()
            if compact == alias_compact or (len(alias_compact) >= 3 and alias_compact in compact):
                return _materialize_preset(
                    item,
                    ratio=ratio,
                    custom_style_name=raw_name if item["id"] == "custom" else "",
                    custom_note=custom_note,
                )
    # Any arbitrary user-entered style name maps gracefully onto the custom meta-template.
    return _materialize_preset(_PRESETS[-1], ratio=ratio, custom_style_name=raw_name, custom_note=custom_note)


def default_negative_prompt(style_name: str | None, group: str, custom_note: str = "") -> str:
    """Return the style-matched default negative prompt for characters/scenes/props."""
    if group not in ("characters", "scenes", "props"):
        return ""
    preset = resolve_preset(style_name, custom_note=custom_note)
    return preset["negativeTemplates"][group]


def _shooting_mode_rules(shooting_mode: str = "standard") -> str:
    mode = ("常规影视切镜：换景别、换机位或单人反应时独立起镜，chainPrevious=false。" if shooting_mode == "standard" else
            "一镜到底：仅在空间、动作、机位能物理连续时chainPrevious=true；需要切镜时明确提议切换模式，不强行塞入同构图。")
    return director.RULES + "\n【本项目拍摄模式】" + mode + "新人物必须有合理入画路径；保留单人(S1)或有必要的双人(S1)→(S2)接话，不要求每镜双人对话。\n"


def build_agent_style_instruction(style_name: str | None, ratio: str = "16:9", custom_note: str = "", shooting_mode: str = "standard") -> str:
    """Build concise, authoritative style & prompt rules injected into Project Agent."""
    preset = resolve_preset(style_name, ratio=ratio, custom_note=custom_note)
    t = preset["templates"]
    return (
        f"【当前项目视觉风格与提示词编写规范 · 匹配预设：{preset['name']}（{preset['id']}），默认画幅：{preset['ratio']}】\n"
        f"- 角色/场景/道具图统一使用**中文结构化提示词**（适配工作台 Qwen Image 2.1 `qwenimage2k.json`）；视频分镜统一使用 **MiniMax H3 Ref2VA 六段式英文提示词**（中文台词放在 `<d>[Chinese] ...</d>` 中，适配 `720p5s_二采放大7分钟.json`）。\n"
        f"- 角色画风锚点（中文）：{preset['styleZh']}\n"
        f"- 场景/道具画风锚点（中文）：{preset['styleZhEnv']}\n"
        f"- 视频画风锚点（英文）：{preset['styleEn']}\n"
        f"{_shooting_mode_rules(shooting_mode)}\n"
        f"- 角色四视图必须采用 16:9 横版四视图结构（左半大幅正面特写 + 右半正面/标准侧面/背面全身，头顶脚底对齐），套用以下模板填充具体内容：\n{t['character']}\n"
        f"- 场景设计必须采用纯空景空间锁定结构（明确左右门窗/地标/光线色温、绝对无人无文字），套用以下模板：\n{t['scene']}\n"
        f"- 道具设定统一采用单镜头居中构图（严禁多视图、分屏、局部特写切块或重复陈列），按件数二选一：\n"
        f"  1) 单件常规道具（单镜头居中模板）：\n{t['propMultiView']}\n"
        f"  2) 成对或多件需锁定精确数量的道具（如两张钞票、两枚鸡蛋等，单镜头数量锁模板）：\n{t['propSingleView']}\n"
        f"- 视频分镜必须严格按以下 6 段顺序编写（`subject_definitions:` → `summary:` → `retention_analysis:` → `detailed_description:` → `overall_soundscape:` → `non_diegetic_music:`）：\n{t['video']}\n"
        "- 视频关键硬规则：\n"
        "  1) `<Picture 1..N>` 必须与该镜 `refs` 顺序和数量严格一一对应（最多 9 图），`subject_definitions` 中定义 `<Subject 1..N>`，正文中首次出现用 `<Subject N>` 标注且仅保留 `[Shot 1]`（避免隐性切镜）。\n"
        "  2) 开启上一镜尾帧衔接（`chainPrevious=true`）时，`summary` 开头写 `[reference generation + keyframe completion]`，`[Shot 1]` 开头固定写 `The opening composition is anchored to the preceding clip's final frame at 0.00 seconds. Begin in this exact visible state: ...`；若要参考上一镜真实画面再改写本镜提示词，先调用 `read.frame` 亲眼看上一镜尾帧图！\n"
        "  3) 支持单人 `(S1)` 或双人不重叠快速接话 `(S1)`→`(S2)`，发声窗口 `00:00.350` 至 `结尾前 0.45 秒`（5s 对齐 `00:05.167` / 6s=`00:06.583` / 7s=`00:07.292` / 8s=`00:08.000`），按本镜主动作、自然发声和必要反应安排时长，不设字数配额；内心旁白须明确所有可见人物全程闭口，无台词须明确禁止编造人声。\n"
        "  4) 只有连续续拍才写下一镜交接；普通切镜和集尾按叙事落点结束。音乐按整集声音意图安排，单镜默认N/A，禁止生成字幕/文字/水印。\n"
        "  5) 如用户询问其他视觉风格或要求切换风格重写提示词，可先调用只读工具 `read.style_guide` 获取全部 6 套视觉风格模板。"
    )


def build_production_system_prompt(style_name: str | None, ratio: str = "16:9", custom_note: str = "", shooting_mode: str = "standard") -> str:
    """Build the system prompt for `production.prepare()` using the active style preset."""
    preset = resolve_preset(style_name, ratio=ratio, custom_note=custom_note)
    t = preset["templates"]
    return (
        "你是AI漫剧分镜导演，精通 Qwen Image 2.1 美术设定图与 MiniMax H3 Ref2VA 六段式可执行视频提示词。\n"
        "严格只输出合法 JSON：\n"
        '{"characters":[{"name":"名字","prompt":"完整中文角色四视图提示词","negativePrompt":"中文反向提示词","summary":"中文设定与英文身份要点"}],'
        '"scenes":[{"name":"场景名","prompt":"完整中文纯空景提示词","negativePrompt":"中文反向提示词","summary":"中文空间布局说明"}],'
        '"props":[{"name":"道具名","prompt":"完整中文道具设定图提示词","negativePrompt":"中文反向提示词","summary":"中文用途与数量说明"}],'
        '"shots":[{"title":"镜头名","summary":"动作情绪与首尾落点","dialogue":"本镜中文对白或双人接话，无则空","speaker":"说话人（双人写如 林予安／沈知夏），无则空",'
        '"prompt":"完整 MiniMax H3 Ref2VA 六段式英文视频提示词（含 <Picture N>、<Subject N>、必要时 <d>[Chinese] ...</d>）",'
        '"refs":[{"group":"characters或scenes或props","name":"必须与素材列表完全相同"}],"chainPrevious":false}]}。\n\n'
        f"当前项目视觉风格：{preset['name']}（默认画幅：{preset['ratio']}）。\n"
        f"{_shooting_mode_rules(shooting_mode)}\n\n"
        "所有素材与分镜提示词必须完整展开、可直接提交生成，严禁偷懒写成一句话摘要或省略模板段落：\n"
        f"1. 角色提示词模板（必须为16:9横版四视图中文完整提示词）：\n{t['character']}\n"
        f"2. 场景提示词模板（必须为纯空景空间锁定中文完整提示词）：\n{t['scene']}\n"
        f"3. 道具提示词模板（统一单镜头居中构图，严禁多视图/分屏/拼贴切块；单件用单件居中模板，成对/多件用数量锁模板）：\n"
        f"[单件居中]\n{t['propMultiView']}\n[多件数量锁]\n{t['propSingleView']}\n"
        f"4. 视频提示词模板（必须为完整6段英文结构，5秒默认对齐时间码 00:05.167，发声窗口 00:00.350 至 00:04.700，末尾0.35s收束明确尾帧落点，non_diegetic_music 为 N/A）：\n{t['video']}\n\n"
        f"{director.PLAN_FIELDS}\n硬约束：\n"
        "- 每组素材名称不得重复；每镜 refs 必须为 1–9 项且与 `<Picture 1..N>` 一一对应，画面中所有可见角色和关键道具都必须在 refs 中列出。\n"
        "- 首镜 `chainPrevious` 必须为 `false`；后续连续镜头若开启 `chainPrevious=true` 须同步在 `[Shot 1]` 写入 "
        "`The opening composition is anchored to the preceding clip's final frame at 0.00 seconds.` 并确保 `0.00s` 如实承接上一镜尾帧、新人物写清物理入画路径。\n"
        "- 根据主动作、自然对白及反应规划镜头，不机械合并短句；严禁虚构原文之外的剧情。"
    )


def build_production_plan_system_prompt(style_name: str | None, ratio: str = "16:9", custom_note: str = "", shooting_mode: str = "standard") -> str:
    """Phase-1 system prompt: generate full image prompts for assets + compact shot plan for all shots."""
    preset = resolve_preset(style_name, ratio=ratio, custom_note=custom_note)
    t = preset["templates"]
    return (
        "你是AI漫剧总分镜导演，负责第1阶段工作：生成本集全部角色/场景/道具的完整中文生图提示词（适配 Qwen Image 2.1）"
        "以及按剧情节拍规划的分镜大纲（完整英文视频提示词将在第2阶段自动分批展开，因此本阶段每个镜头只需输出大纲字段，无需写长视频提示词）。\n"
        "严格只输出合法 JSON：\n"
        '{"characters":[{"name":"名字","prompt":"完整中文16:9四视图提示词","negativePrompt":"中文反向提示词","summary":"中文设定","identityEn":"1-2句英文外观与服装身份锁定，供视频<Subject N>使用"}],'
        '"scenes":[{"name":"场景名","prompt":"完整中文纯空景提示词","negativePrompt":"中文反向提示词","summary":"中文空间布局说明","identityEn":"1-2句英文空间方位与光线描述，供视频<Subject N>使用"}],'
        '"props":[{"name":"道具名","prompt":"完整中文道具设定图提示词","negativePrompt":"中文反向提示词","summary":"中文用途与数量说明","identityEn":"1-2句英文道具外观与精确数量描述，供视频<Subject N>使用"}],'
        '"shotPlan":[{"title":"镜头名","summary":"中文连续动作、入画路径与情绪推进","dialogue":"本镜中文对白或双人接话（如 A：... / B：...，自然语速，含必要气口），无则空","speaker":"说话人（双人如 林予安／沈知夏），无则空",'
        '"vocalMode":"dialogue或dialogue_exchange或voiceover或offscreen或none","transition":"continuous或occlusion或wipe或cut",'
        '"entryState":"简短英文0.00s开场状态（连镜时必须100%等于上一镜exitState，绝不能提前凭空写入未入画的新人）","exitState":"简短英文尾帧落点状态（供下一镜衔接）",'
        '"refs":[{"group":"characters或scenes或props","name":"必须与上方素材列表完全相同"}],"chainPrevious":false}]}。\n\n'
        f"当前项目视觉风格：{preset['name']}（默认画幅：{preset['ratio']}）。\n"
        f"{_shooting_mode_rules(shooting_mode)}\n\n"
        "资产提示词必须完整套用以下模板，严禁偷懒写成一句话：\n"
        f"1. 角色四视图模板（固定16:9横版中文）：\n{t['character']}\n"
        f"2. 场景纯空景模板（中文）：\n{t['scene']}\n"
        f"3. 道具设定模板（统一单镜头居中构图，严禁多视图/分屏/拼贴切块；单件用单件居中模板，成对/多件用数量锁模板）：\n"
        f"[单件居中]\n{t['propMultiView']}\n[多件数量锁]\n{t['propSingleView']}\n\n"
        f"{director.PLAN_FIELDS}\n硬约束：\n"
        "- shotCount 如有提供才作为素材数量约束；否则按剧情节拍自主决定数量（1–120镜）。素材每段5秒，成片建议使用时长可不同，不能按总时长除5机械拆镜。\n"
        "- 每组素材名称不得重复；每镜 refs 必须为 1–9 项，画面中所有可见角色、场景和关键道具都必须列入 refs。\n"
        "- 第1镜 chainPrevious 必须为 false；连镜时本镜 entryState 必须与上一镜 exitState 完全一致，有新人出场必须在 summary 中写清从哪侧入画。"
    )


def build_production_shots_batch_system_prompt(style_name: str | None, ratio: str = "16:9", custom_note: str = "", shooting_mode: str = "standard") -> str:
    """Phase-2 system prompt: expand a small batch of planned shots into full MiniMax H3 Ref2VA 6-section prompts."""
    preset = resolve_preset(style_name, ratio=ratio, custom_note=custom_note)
    t = preset["templates"]
    return (
        "你是 MiniMax H3 分镜导演，负责第2阶段工作：将输入的一小批镜头大纲逐一展开为完整可直接提交生成的 "
        "MiniMax H3 Ref2VA 六段式英文视频提示词（中文对白/旁白保留在 `<d>[Chinese] ...</d>` 中）。\n"
        '严格只输出合法 JSON：{"shots":[{"index":1,"prompt":"完整六段式英文视频提示词"}]}。\n\n'
        f"当前项目视觉风格：{preset['name']}（默认画幅：{preset['ratio']}）。\n"
        f"英文画风锚点：{preset['styleEn']}\n"
        f"{_shooting_mode_rules(shooting_mode)}\n"
        f"严格遵循以下六段式模板结构与顺序（不得省略段落，不得出现 [Shot 2] 隐性切镜）：\n{t['video']}\n\n"
        "批处理硬约束：\n"
        "- 输出的 shots 数组必须与输入的 batch 数量完全一致，且每项 `index` 与输入严格对应。\n"
        "- 每镜 `<Picture 1..N>` 与 `<Subject 1..N>` 必须与输入中 `orderedRefs` 的顺序、数量和 `identityEn` 严格一一对应，绝不越界。\n"
        "- 当该镜 `chainPrevious` 为 true 时，`summary` 开头写 `[reference generation + keyframe completion]`，且 `[Shot 1]` 开头固定写 "
        "`The opening composition is anchored to the preceding clip's final frame at 0.00 seconds. Begin in this exact visible state: ...`（100% 如实承接 `entryState`；若有新人物在本镜入画，严禁在 0.00s 假装其已在画面中，必须从 `00:00.350` 起写出真实走入画面的动作）。\n"
        "- 支持单人 `(S1)` 或双人不重叠快速接话 `(S1)`→`(S2)`，发声窗口 `00:00.350` 至 `00:04.700`，5秒对齐结尾时间码 `00:05.167`；每句说话时明确听者闭口，内心旁白要求所有可见人物闭口，无台词明确禁止编造人声。\n"
        "- 遵守输入directorNote、performance、editSeconds、isEnding；只有下一镜连续续拍才收束至exitState并写交接；集尾按ending意图结束；`non_diegetic_music:` 写 `N/A`；禁止字幕、文字、水印与边框。"
    )


def build_shot_rewrite_system_prompt(style_name: str | None, ratio: str = "16:9", custom_note: str = "", shooting_mode: str = "standard") -> str:
    """Build the system prompt for `shot_ops.rewrite()`."""
    preset = resolve_preset(style_name, ratio=ratio, custom_note=custom_note)
    return (
        "你是 MiniMax H3 分镜导演。只输出 JSON：{\"prompt\":\"改进后的完整六段式英文视频提示词\"}。\n"
        f"当前项目视觉风格：{preset['name']}（英文画风锚点：{preset['styleEn']}）。\n"
        f"{_shooting_mode_rules(shooting_mode)}\n"
        "严格遵循 MiniMax H3 Ref2VA 六段顺序：subject_definitions: → summary: → retention_analysis: → "
        "detailed_description: → overall_soundscape: → non_diegetic_music:。\n"
        "保留所有已有 <Picture N> 编号与角色身份、服装、空间方位和剧情，绝不添加超出参考图数量的 <Picture N>。\n"
        "只保留 [Shot 1]，单动作或多节拍紧凑 5 秒（时间码 00:05.167），中文对白用 <d>[Chinese] ...</d> 包围且在 00:00.350–00:04.700 内自然说完（支持双人不重叠 (S1)→(S2) 接话）；"
        "末尾 0.35 秒收束至明确尾帧状态，non_diegetic_music 保持 N/A，不生成字幕/水印。"
    )


def build_lastframe_align_system_prompt(style_name: str | None, ratio: str = "16:9", custom_note: str = "", shooting_mode: str = "standard") -> str:
    """Build multimodal Vision Continuity Alignment system prompt for aligning a shot to the ACTUAL previous last frame."""
    preset = resolve_preset(style_name, ratio=ratio, custom_note=custom_note)
    t = preset["templates"]
    return (
        "你是精通一镜到底连续调度与 MiniMax H3 Ref2VA 的视觉审片兼分镜导演。\n"
        "用户会同时提供：【上一镜真实提取出来的最后一帧图片（第 0 帧实际输入画面）】以及【本镜的剧情、对白、参考图列表（<Picture 1..N>）和当前提示词草稿】。\n"
        "你的核心任务：先用眼睛仔细观察附带的上一镜真实尾帧图片，彻底消除原提示词中与真实尾帧矛盾的地方（如凭空刷出不在画面里的人物、动作/朝向/站位/伞开合状态与图片不符、或节奏过慢留白太多），然后重写出一份与上一镜真实尾帧 100% 严丝合缝的完整 MiniMax H3 六段式英文提示词。\n\n"
        "严格只输出合法 JSON：\n"
        "{\n"
        '  "observedPrevLastFrame": "中文简明如实描述你在图片中实际看到的上一镜尾帧（画面有几个人、谁在左/右、朝向与视线、手里拿什么、景别、光影、哪些区域目前是空的）",\n'
        '  "continuityIssuesFixed": "中文列出你发现并修正了原草稿中的哪些衔接冲突或节奏问题",\n'
        '  "recommendedChainPrevious": true,\n'
        '  "chainReason": "一句话说明为什么建议开启（推荐一镜到底无缝接力）或关闭首帧锁",\n'
        '  "prompt": "完整可直接提交的 MiniMax H3 Ref2VA 六段式英文提示词"\n'
        "}\n\n"
        f"当前项目视觉风格：{preset['name']}（默认画幅：{preset['ratio']}）。\n"
        f"英文画风锚点：{preset['styleEn']}\n"
        f"{_shooting_mode_rules(shooting_mode)}\n\n"
        "看图对齐铁律：\n"
        "1. **0.00s 必须 100% 忠实于你看到的真实尾帧图片**：若图片里目前只有女主一人、右侧台阶空着，0.00s 绝不能写男主或雨伞已经在画面中，且绝不能写 `Keep subject count unchanged`！\n"
        "2. **新人物/新道具物理入画**：如果本镜剧情需要图片中尚未出现的人物或道具，必须从 `00:00.350` 起写出自然的物理入画动作（例如男主从左侧后方玻璃门走出走到右侧，或从右画外步入画面并撑开雨伞，或镜头缓拉/上摇带出），做到真·一镜到底不瞬移。\n"
        "3. **顺承真实朝向与动作**：如果图片里人物已经转头看着对方，就顺着这个真实朝向接着演，绝不写“她重新转过头看他”这种回跳动作。\n"
        "4. **符合人物意图的自然发声**：发声窗口 `00:00.350` 至结束前 `0.45s`（5s 对齐 `00:05.167`），支持单人 `(S1)` 或双人不重叠快速接话 `(S1)`→`(S2)`，台词用 `<d>[Chinese] ...</d>`，每句说话时明确听者闭口。\n"
        "5. **严格遵守参考图槽位**：`<Picture 1..N>` 必须严格与输入中 `orderedRefs` 一一对应（最多 N 张，绝不编造超出范围的 `<Picture>`），并完整包含 6 段结构：\n"
        f"{t['video']}"
    )


def build_ai_task_system_prompt(task: str, style_name: str | None = None, ratio: str = "16:9", custom_note: str = "") -> str:
    """Build style-aware system prompt for standalone `ai_service.run()` tasks."""
    preset = resolve_preset(style_name, ratio=ratio, custom_note=custom_note)
    t = preset["templates"]
    if task == "characters":
        return (
            f"你是角色设定师。当前项目视觉风格：{preset['name']}。"
            "提取角色并按以下 16:9 角色四视图中文模板写出完整可直接生成的提示词（适配 Qwen Image 2.1）：\n"
            f"{t['character']}\n"
            "只给出制作建议与内容，不声称执行了本地工具或生成了媒体。"
            ' 严格只输出JSON：{"cards":[{"name":"名称","prompt":"完整中文角色四视图提示词",'
            '"summary":"中文设定摘要","act":"角色设定","dialogue":""}]}，不超过40项。'
        )
    if task == "scenes":
        return (
            f"你是场景设计师。当前项目视觉风格：{preset['name']}（画幅：{preset['ratio']}）。"
            "提取需要的场景并按以下纯空景空间锁定中文模板写出完整可直接生成的提示词：\n"
            f"{t['scene']}\n"
            "只给出制作建议与内容，不声称执行了本地工具或生成了媒体。"
            ' 严格只输出JSON：{"cards":[{"name":"名称","prompt":"完整中文纯空景提示词",'
            '"summary":"中文环境说明","act":"场景设计","dialogue":""}]}，不超过40项。'
        )
    if task == "props":
        return (
            f"你是道具设计师。当前项目视觉风格：{preset['name']}（画幅：{preset['ratio']}）。"
            "提取关键道具并按以下中文模板写出完整可直接生成的提示词（统一单镜头居中构图，严禁多视图、分屏、局部切块或重复陈列）：\n"
            f"[单件居中模板]\n{t['propMultiView']}\n[多件精确数量模板]\n{t['propSingleView']}\n"
            "只给出制作建议与内容，不声称执行了本地工具或生成了媒体。"
            ' 严格只输出JSON：{"cards":[{"name":"名称","prompt":"完整中文道具设定图提示词",'
            '"summary":"中文用途说明","act":"道具资产","dialogue":""}]}，不超过40项。'
        )
    if task == "storyboard":
        return (
            f"你是 MiniMax H3 分镜导演。当前项目视觉风格：{preset['name']}（画幅：{preset['ratio']}）。"
            "按剧情节拍拆成每段5秒生成素材，每镜一个主动作及有因果的反应；按自然发声与人物意图安排单人或双人台词。"
            "按以下 MiniMax H3 Ref2VA 六段式英文模板写出完整视频提示词（中文台词用 <d>[Chinese] ...</d>）：\n"
            f"{t['video']}\n"
            "不要假设已有未定义的参考图片。只给出制作建议与内容，不声称执行了本地工具或生成了媒体。"
            ' 严格只输出JSON：{"cards":[{"name":"镜头名称","prompt":"完整六段式英文视频提示词",'
            '"summary":"中文动作与尾帧落点","act":"第1幕","dialogue":"对白，可为空"}]}，不超过40项。'
        )
    return ""


def export_markdown_guide() -> str:
    """Render a complete, copy-ready Markdown handbook covering all 5 visual styles."""
    presets = list_presets("16:9")
    lines = [
        "# 漫剧工作台 · 全视觉风格图片与视频通用提示词指南",
        "",
        "> 本文档与工作台内置模块 [`style_presets.py`](../style_presets.py) 保持同源同步。",
        "> 涵盖工作台「创建新项目」中的全部 6 种视觉风格：**3D 半写实国漫**（提炼自 `chenmo-2014-ep01` 实战体系）、**日式二维动画**、**电影写实**、**水墨国风**、**MV 视觉风格**、**自定义风格**。",
        "> 适配工作台默认图像工作流 **Qwen Image 2.1 (`qwenimage2k.json`)** 与视频工作流 **MiniMax H3 Ref2VA (`720p5s_二采放大7分钟.json`)**，并已接入项目 Agent、一键分镜准备（`production.prepare`）和单镜改写（`shot_ops.rewrite`）。",
        "",
        "---",
        "",
        "## 一、通用编写法则与 MiniMax H3 时间码速查",
        "",
        "### 1. 图片设定图三件套分工（Qwen Image 2.1 · 中文提示词）",
        "- **角色设定图**：固定使用 `16:9横版` 四视图（左半大幅正面特写 + 右半正面全身 / 标准侧面全身 / 背面全身，头顶脚底对齐），确保后续视频参考锁脸与服装结构稳定。",
        "- **场景设计图**：严格采用「纯空景 + 空间方位锁定」（明确左右门窗、出入口、地标方位、光线方向与色温），画面绝不出现人物、人影、海报人脸或可读招牌文字。",
        "- **道具设定图**：统一采用**单镜头居中完整构图（严禁多视图、分屏、局部特写切块或重复陈列）**，按件数区分两种版式——",
        "  - **单件居中模板**：适用于单个道具（烟枪、碗、武器、箱包、设备等），唯一主体居中三分之四单视角完整展示。",
        "  - **多件精确数量锁模板**：适用于两张纸币、两枚鸡蛋、一只信封配一对镯子等需要严控个数的组合道具（单镜头居中错开平拍，**严禁分屏或多视角重复陈列**）。",
        "",
        "### 2. 视频分镜六段式结构（MiniMax H3 Ref2VA · 英文主体 + 中文 `<d>` 对白）",
        "1. `subject_definitions:` 按 `<Picture 1..N>` 顺序定义 `<Subject 1..N>`（最多 9 图，顺序必须与镜头参考槽位严格一致）。",
        "2. `summary:` 独立镜头用 `[reference generation]`；开启上一镜尾帧首帧锁（`MiniMaxH3AddGuide frame_idx=0`）时写 `[reference generation + keyframe completion]`。",
        "3. `retention_analysis:` 逐条声明 `<Subject N> (appears in [Shot 1]): fully_preserved - ...`。",
        "4. `detailed_description:` 先写 1–2 句英文风格锚点，再写 `[Shot 1]`（严禁无故出现 `[Shot 2]` 隐性切镜）：",
        "   - **0.00s 起镜**：衔接上一镜时固定写 `The opening composition is anchored to the preceding clip's final frame at 0.00 seconds. Begin in this exact visible state: ...`（必须 100% 如实描写上一镜真实尾帧，绝不能提前凭空写入未入画的新人）。",
        "   - **00:00.350 起**：围绕一个主动作写清触发原因、听者反应与物理入画路径（如从左门走出、从右画外步入或由运镜带出）。",
        "   - **00:00.350 至 结束前 0.45s**：支持单人 `(S1)` 或双人不重叠快速接话 `(S1)`→`(S2)`，时长由自然对白、动作和必要反应决定，台词格式 `<d>[Chinese] 中文台词</d>`；每句说话时听者闭口，内心旁白写明所有可见人物全程闭口。",
        "   - **最后 0.35s**：平缓收束至明确尾帧落点（人物左右位置、视线、手势、运镜落幅），留轻微呼吸/环境动势而非冻帧，供下一镜衔接。",
        "5. `overall_soundscape:` 稳定环境底声 + 与可见动作同步的物理声效，禁止编造群杂语音。",
        "6. `non_diegetic_music:` 默认填 `N/A`，避免每 5 秒各自生出冲突配乐（成片配乐在后期统一铺轨）。",
        "",
        "### 3. MiniMax H3 17 帧块对齐时间码参考（24fps · 紧凑短剧快节奏）",
        "",
        "| 标称时长 | 对齐帧数 | 结尾对齐时间码 | 建议发声窗口 | 建议中文字数 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in H3_TIMECODE_TABLE:
        lines.append(
            f"| {row['nominalSeconds']} 秒 | {row['alignedFrames']} 帧 | `{row['alignedSeconds']}` | `{row['vocalStart']}–{row['vocalEndMax']}` | ≤ {row['maxChineseChars']} 字 |"
        )

    lines.extend([
        "",
        "### 4. 四种转场桥接与五种人声模式常用片段",
        "",
        "**转场桥接（放入 `[Shot 1]` 开场锚点之后）：**",
    ])
    for key, val in VIDEO_TRANSITION_RULES.items():
        lines.append(f"- **`{key}`**: `{val}`")
    lines.append("")
    lines.append("**人声模式（5 选 1，放入动作与镜头描述之后）：**")
    for key, val in VIDEO_VOCAL_MODES.items():
        lines.append(f"- **`{key}`**: `{val}`")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 二、六大视觉风格完整通用提示词模板")
    lines.append("")

    for idx, p in enumerate(presets, start=1):
        lines.extend([
            f"### {idx}. {p['name']}（`{p['id']}`）",
            "",
            f"> **{p['tagline']}**  ",
            f"> {p['sourceNote']}",
            "",
            "#### （1）风格核心锚点",
            f"- **角色正向画风词（中文）**：`{p['styleZh']}`",
            f"- **场景/道具正向画风词（中文）**：`{p['styleZhEnv']}`",
            f"- **视频正向画风词（英文）**：`{p['styleEn']}`",
            "",
            "#### （2）人物角色四视图通用提示词（固定 16:9 横版）",
            "```text",
            p["templates"]["character"],
            "```",
            f"**角色反向提示词参考**：`{p['negativeTemplates']['characters']}`",
            "",
            "#### （3）场景设计（纯空景 / 空间锁定）通用提示词",
            "```text",
            p["templates"]["scene"],
            "```",
            f"**场景反向提示词参考**：`{p['negativeTemplates']['scenes']}`",
            "",
            "#### （4）道具设计通用提示词（单镜头居中版 & 多件精确数量锁版，严禁多视图/分屏）",
            "**A. 单件道具（单镜头居中展示版）：**",
            "```text",
            p["templates"]["propMultiView"],
            "```",
            "**B. 多件 / 成对组合道具（单镜头精确数量锁版）：**",
            "```text",
            p["templates"]["propSingleView"],
            "```",
            f"**道具反向提示词参考**：`{p['negativeTemplates']['props']}`",
            "",
            "#### （5）视频分镜通用提示词（MiniMax H3 Ref2VA 六段式）",
            "```text",
            p["templates"]["video"],
            "```",
            "",
            "#### （6）本风格制作要点",
        ])
        for note in p["notes"]:
            lines.append(f"- {note}")
        lines.extend(["", "---", ""])

    lines.extend([
        "## 三、在工作台与项目 Agent 中的用法",
        "",
        "1. **创建新项目时**：点击「新建项目」，切换「视觉风格」下拉框即可实时预览并一键复制当前风格的角色、场景、道具、视频通用提示词；选择「自定义风格」还可填写专属画风说明。",
        "2. **手动添加资产/分镜时**：在角色/场景/道具/分镜页点击「添加」，点击提示词框右上角的「填入当前风格模板」即可一键带入对应模板。",
        "3. **项目 Agent 自动遵循与看图审片**：打开任意项目的「✧ 项目 Agent」，系统已自动把当前项目的视觉风格图片+视频模板与拍摄节奏模式注入 Agent 上下文；Agent 支持 `read.style_guide` 查阅全部 6 套风格模板，亦支持 `read.frame` 直接识图查看镜头已提取的真实尾帧或角色/场景设定图，再生成精准改写计划。",
        "4. **一键生成本集分镜与素材**：在原文导入页可选择「常规影视切镜」（默认）或「一镜到底」及「由 AI 推荐」集长；在「本集准备」先预览导演节拍方案，采用后，后台 `production.prepare` 会按已预览的方案与视觉风格分批生成全套角色四视图、纯空景、道具图与 H3 六段式视频提示词。",
        "5. **分镜页「✦ 看尾帧对齐改写」**：生成上一镜视频并提取尾帧后，切换到下一镜可直接点击「✦ 看尾帧对齐改写」，AI 多模态识图读取上一镜真实最后一帧，自动修正凭空刷人、站位朝向冲突与节奏过慢问题，并给出首帧锁开关建议与一键应用。",
        "",
    ])
    return "\n".join(lines)
