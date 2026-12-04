# Windows 11 使用说明

## 环境准备
安装 Windows x64 Python 3.12 和可用的 Node.js LTS（22.18+ 或 24.12+），确认 python 或 py、node、npm.cmd 可用。安装脚本在工程根目录下创建 .venv，安装 npm 与 Python 依赖，创建 backend/.env 并初始化 default 项目。命令均从含 scripts 的项目目录执行。
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```
写作服务的运行数据在 data/projects/<项目标识>/。本机模型缓存通常位于用户目录的 .cache/huggingface 下。预先下载模型后可在设置中填写完整本地路径；断网模式可在启动前设置 $env:HF_HUB_OFFLINE='1'。CUDA 需要与显卡驱动匹配的 PyTorch 版本。

## 生产启动与开发启动
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start.ps1
```
脚本先执行类型检查和 Vite 构建，随后运行单进程 Uvicorn，入口 http://127.0.0.1:18080 。停止使用 Ctrl+C。开发阶段运行下方脚本，访问 Vite 打印的本机地址。默认 5173，如占用会顺延；/api 代理至 18080。两个模式请分别运行。
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-dev.ps1
```

## 配置与文件
所有项目共用模型设置，进度、正文和文件按项目隔离。正文生成与重写、剧情总结、反馈分析分别配置接口协议、服务地址、密钥和模型 ID。新安装的文本模型和地址初始为空。设置页提交新 API Key 后仅显示配置状态，留空保留原值。要清除密钥，可退出服务，在 `backend/.env` 删除对应行的值。改动数据目录会切换项目根路径。要搬迁小说，先停服务，复制整个 `projects` 文件夹到新根目录，再修改 `DATA_DIR`。

Chat Completions 填写服务提供的 API 根地址（常见路径为 `/v1`），客户端会附加 `/chat/completions`。正文生成和反馈分析的输出上限字段可按服务要求选择 `max_tokens` 或 `max_completion_tokens`。GenerateContent 填写服务根地址，由适配器构建请求路径。采样参数留空时使用模型默认值。
项目的 `prompts` 保存正文、重写、总结和反馈学习模板。已有项目首次打开时补齐 `feedback_update.md`，可从「写作反馈」或「Prompt 管理」编辑。更改模板后需要重新预览。写作约束文档在写作反馈页编辑、审核和恢复。
memory/characters、organizations、locations 以文件名或 YAML 的 name 精确匹配。例如创建 memory/characters/夏柔.yaml 并保存以下内容。
```yaml
name: 夏柔
keywords: [阿柔]
设定: 航海测绘师
当前状态: 正在北港等船
```
worldbook 条目支持 Markdown 头部 YAML 的 keywords 列表。memory/world 固定提供世界观。memory/events 的 Markdown 每个事件使用一个标题，YAML 可使用 events 列表。正文、归档、提示词与 drafts 均在正式向量索引的来源范围之外。
总结草稿含 source_checkpoint 来源标记。「整理为正式总结」会保留此标记，确认内容后再保存。来源失效后，相关片段即时退出检索。没有来源标记的事件、人物、组织、地点和正式总结，在首次读取或保存时绑定到当前时间线位置。之前轮次被改写或回滚时，对应记忆保留在磁盘供核对。重新确认仍适用的无标记文件可在编辑器再次保存。索引记录文件哈希，外部编辑后请手动重建。

## 备份与恢复
先停止开发服务、生产服务和正在写入记忆的编辑器，然后运行以下命令。备份脚本写入 backups/ 下的新 ZIP 并验证 CRC。
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\backup.ps1
```
备份包含所有项目的 SQLite、Markdown、YAML、项目提示词和活动索引。另行保管 backend/.env。恢复时将 ZIP 解压至一个新目录，保证其中有 projects 子目录；将 DATA_DIR 指向这个新目录，启动后核对轮次与记忆。原目录可继续保留。

## 测试
```powershell
Push-Location backend
..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
Pop-Location
npm.cmd run test:unit --prefix frontend -- --run
npm.cmd run build --prefix frontend
```
默认测试使用临时项目与模型替身，SDK 适配测试使用回环 HTTP 服务。要验证实际 CPU 中文检索，先缓存默认模型，在同一 PowerShell 设置 $env:TALETHREAD_TEST_LOCAL_MODEL='1' 后再次运行后端测试。真实模型连接可在设置页用对应配置测试。

## 升级已有作品与调试检索

1. 升级前可按上节停服备份。启动后选择作品。已有设定和历史文件可保持原位置，本次升级无需修改 SQLite 表。
2. 打开「模型与 API」核对各用途的模型。旧版正文生成连接按 GenerateContent 读取，旧版总结连接按 Chat Completions 读取。已配置反馈模型的旧版设置，以原先使用的总结地址和密钥初始化反馈连接。保存设置后，各用途独立保存。点击「测试连接」可在保存前验证表单，测试使用简短示例文本。
3. 使用 Ollama 时先启动本机 Ollama 并下载所选向量模型，例如 `ollama pull qwen3-embedding:0.6b`。在设置中选 Ollama，填写对应模型名和本机服务地址，测试成功后保存。Sentence Transformers 用户可以继续使用原模型。
4. 在「人物设定」等入口选择目录或文件，可以创建多级目录、编辑或归档文件。人物、组织、地点和世界书条目仅在当前粗纲包含条目的某个 aliases 或 keywords 值时读取全卡。要用正式名称触发读取，请把名称也填入 keywords。事件文件可用 Markdown 开头的 YAML 填写 characters、organizations、locations、event_type 名称列表。
5. 「工作室设置 → RAG 参数」按作品保存。先用历史文件预览切块，再保存参数。「RAG Studio → Overview」重建索引。旧格式活动索引会提示重建。新集合验证成功后切换，构建失败时旧清单保留。
6. 在 Query Playground 输入粗纲，查看候选数、排名、原文、距离和过滤原因。Chunk Browser 和 Metadata Explorer 支持分页、来源筛选和打开原文件。Cosine Distance 越小越接近。更改文件后重建可纳入新内容。

如果本机使用 HTTP 代理，运行 SDK 本地回环测试前可设置 $env:NO_PROXY='localhost,127.0.0.1'。
