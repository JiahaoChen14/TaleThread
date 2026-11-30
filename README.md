# TaleThread
在 Windows 11 本机运行的中文 AI 小说创作工具。写下粗略剧情大纲，用 Gemini 生成和重写正文，按轮次保存版本。DeepSeek 将选中正文整理为可编辑的剧情总结。长期记忆由作者维护，通过本地中文向量模型检索。

## 启动
在本目录打开 PowerShell。首次安装需要 Python 3.12 x64 和 Node.js LTS（已验证 Node 24.22）。
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start.ps1
```
打开 http://127.0.0.1:18080 。设置页填写 Gemini 密钥与账户可用的模型名，按需配置 DeepSeek。密钥保存在 backend/.env，API 仅读取配置状态。开发模式使用 scripts/start-dev.ps1。

## 第一次写作
1. 在「写作台」填写粗纲，点击「生成正文」。成功后保存并选用 V1。首次生成失败时可在原轮重试。
2. 修改正文并「保存为新版本」，或输入重写要求并「重写正文」。下拉框选中的版本就是当前有效版本。「新一轮」开启下一段剧情。
3. 在「创作历史」预览各版本、采用旧版或回滚。归档轮次仍可查看。
4. 在「工作室设置 → 自动总结」设置间隔、立即总结、查看覆盖范围。待总结轮次达到间隔后，生成下一轮正文时会并行生成前面轮次的 Markdown 总结草稿。可在记忆库将草稿整理为正式文件。
5. 在「RAG Studio → Overview」手动重建，然后用粗纲测试检索。默认模型 BAAI/bge-small-zh-v1.5 在 CPU 上运行；首次使用需要下载权重，也支持本地模型目录。

## 项目内容
```text
backend/app/      API、配置、SQLAlchemy 模型、写作、时间线、文件和索引
backend/tests/    隔离的 API、SDK、回滚和索引测试
frontend/src/     Vue 3、TypeScript、Router、Pinia、Element Plus
prompts/          新建项目的默认模板
data/projects/    各作品独立的数据库、记忆、模板和向量索引
scripts/          Windows 安装、开发启动、生产启动与离线备份
docs/             架构、数据模型、接口、实施与使用说明
```
安装、备份与恢复见 [Windows 使用说明](docs/WINDOWS_SETUP.md)。数据关系见 [数据模型](docs/DATA_MODEL.md)。验收结果与已知边界见 [项目状态](PROJECT_STATUS.md)。
