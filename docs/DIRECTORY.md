# 目录与维护

项目按前端、后端、工作流、数据、测试和开发记录分开存放。

| 路径 | 用途 | 修改注意 |
| --- | --- | --- |
| `server.py` | 启动入口，调用 `backend.server.main` | 支持绝对路径启动 |
| `start.bat` | Windows 双击启动 | 先切换到安装目录 |
| `requirements.txt` | Python 依赖 | 首次安装使用 pip |
| `frontend/pages/*.html` | 页面结构 | 使用 `/assets/js/`、`/assets/css/` 引入资源 |
| `frontend/js/` | 页面逻辑、公共 UI、工作流构建与初始目录定义 | `qwen_workflow.js` 从原始 JSON 编译 |
| `frontend/css/styles.css` | 公共样式与响应式布局 | 全站共用 |
| `backend/server.py` | HTTP 路由、资源白名单、启动与后台调度 | 不直接公开磁盘目录 |
| `backend/paths.py` | 安装目录与资源位置 | 不依赖当前工作目录 |
| `backend/creative_context.py` | 所有创作入口共用的项目要求 | 按任务隔离，参与检查点签名 |
| `backend/agent_context.py` | 当前范围索引与全项目分页检索 | 正文、提示词和版本按需读取 |
| `backend/agent_undo.py` | 单次内容修改的逆向字段记录 | 预览、版本检查与冲突保护 |
| `backend/project_agent.py`、`agent_workflow.py` | Agent 计划、执行、预览、记忆与续作 | 写入有版本检查 |
| `backend/production.py`、`director.py`、`shot_ops.py` | 故事分集、导演方案与镜头操作 | 复用现有制作流程 |
| `backend/render_queue.py`、`comfy_progress.py` | 生成队列、恢复与进度 | 实际生成由 ComfyUI 执行 |
| `backend/*store.py` | 项目、媒体、任务与工作空间存储 | 数据写入 `data/` |
| `backend/media_runtime.py`、`delivery.py` | 媒体检测、裁切与交付 | 不移动已有媒体 |
| `backend/ai_service.py`、`model_config.py`、`style_presets.py` | 模型请求、配置和提示词规则 | 凭据保存在数据目录，不放入前端 |
| `backend/story_sections.py`、`subtitle_timing.py` | 故事文档与字幕时间换算 | 沿用已有格式 |
| `backend/workflow_adapter.py` | 原始 Qwen 图到 API 模板的无损转换 | 使用模块命令运行 |
| `tools/workflow_bridge.cjs` | 服务端调用前端同一套工作流构建器 | 相对脚本位置加载前端文件 |
| `tools/check.py` | 完整语法与回归检查 | 可从任意工作目录调用 |
| `workflows/*.json` | 原始 ComfyUI 工作流 | 目录重排不修改节点或参数 |
| `resources/templates/` | 保留的模板资源 | 新项目仍从空白正文开始 |
| `resources/production/` | 可选旧项目参考资料 | 已删除的参考资料不会恢复 |
| `data/` | 项目、媒体、模型配置、队列与备份 | 本次没有移动数据，迁移机器时需保留整个目录 |
| `tests/` | Python、JavaScript 回归与真实启动/资源路径测试 | 使用临时数据、模拟模型和生成边界 |
| `dev/archive/` | 以前的临时检查、发布副本与日志 | 历史快照，包含旧路径；不作为当前启动入口 |
| `dev/screenshots/` | 开发验收截图和旧服务日志 | 不被网站公开 |
| `dev/backups/` | 代码备份、原位置清单与数据完整性校验记录 | 不被网站公开 |

## 启动

在项目根目录运行 `python server.py`，或双击 `start.bat`。也可运行 `python -m backend.server`。

默认数据目录为安装目录下的 `data/`；环境变量 `MANJU_DATA_DIR` 仅用于独立数据实例。相对值也按安装目录解释。`PORT` 和 `COMFY_URL` 的使用方式不变。

## 验证

```powershell
python tools/check.py
```

检查前端脚本语法、全部 Python 和 Node.js 测试。目录测试会从临时工作目录启动真实 `server.py`，使用临时数据，检查所有页面与资源、旧资源链接兼容、接口保存和私有路径隔离。

分别执行：

```powershell
python -m unittest discover -s tests -p 'test_*.py'
node --test tests/workbench.test.cjs tests/story.test.cjs tests/studio.test.cjs tests/background.test.cjs tests/agent_guidance.test.cjs
```

重新编译 Qwen API 模板时，在项目目录运行 `python -m backend.workflow_adapter`。此命令只更新 `frontend/js/qwen_workflow.js`，原始 JSON 保留在 `workflows/`。

## 路径兼容

页面 URL 与 API URL 保持原样；页面源码移动到 `frontend/pages/`。旧 `/app.js`、`/styles.css` 等链接保留为资源映射，以便旧页面刷新期间继续加载。新页面使用规范的 `/assets/js/` 和 `/assets/css/`。

后端、配置、模板、开发归档和测试目录不作为静态目录开放。新增可公开资源时需要加入服务端白名单。
