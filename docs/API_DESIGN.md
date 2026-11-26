# HTTP API
同源 /api。项目范围请求带 project_id 查询参数，默认 default。完整字段、约束、响应示例可在运行后的 /docs 查看。
|资源|操作|
|---|---|
|health、projects|健康检查，列出、新建和读取项目|
|turns、history|创建待写任务，列出轮次与归档|
|turns/{id}|获取轮次及全部版本|
|generate、rewrite、edit、select-version、versions|首次生成或重新生成，从选中版本重写，手动保存新版，选择版本，读取版本|
|history/rollback|保留目标轮次并归档其后内容|
|summaries、summaries/status、summaries/generate、summaries/{id}|历史、指针、立即总结与详情|
|memory/files|列举文件、按项目相对路径读取、保存 Markdown/YAML|
|rag/rebuild、rag/status、rag/search|同步重建、查看活动索引、按类型检索|
|settings|读取配置与密钥状态，更新设置|
失败使用 HTTP 错误码和 detail。外部模型失败时保持已有版本与指针。自动总结失败单独返回提示，正文已经提交。
