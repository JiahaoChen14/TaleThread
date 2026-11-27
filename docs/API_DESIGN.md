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

## 角色属性接口

以下路径相对于 /api，同样使用 project_id 隔离。

|方法和路径|行为|
|---|---|
|GET characters|同步人物文件，返回属性配置、人物列表及最新有效轮号|
|POST characters/definitions · PUT / DELETE characters/definitions/{id}|创建、修改或安全删除属性|
|PUT characters/{cid}/initial/{aid}|提交 value，null 清除初始值|
|GET characters/{cid}/history|through 指定截止轮次，inactive 包含失效操作，attribute_id 筛选历史|
|GET / PUT characters/{cid}/versions/{gid}/{aid}|读取版本操作与编辑标记，或以有序数组原子替换。前端回传 expected_revision，版本或前置值发生变化时返回 409|
|PUT characters/{cid}/relink|传入 replacement_id，将归档人物关联到尚无属性记录的活动文件|
|PATCH memory/files/{path}|传入同目录的新 path，重命名人物文件|

写入操作接受 DIRECT、SUBTRACT、DIVIDE 作为输入方式，并转换为三种持久化操作。历史行返回状态、参数及异常原因；只有有效时间线返回可计算的前后值。

## 工作室接口

|方法与路径（相对 /api）|用途|
|---|---|
|POST settings/test/{provider}|测试当前表单中的 gemini、deepseek 或 embedding 配置，返回模型、耗时、能力或维度|
|GET memory/tree|列出文件与空目录，path 为完整项目相对路径|
|POST memory/folders、PATCH / DELETE memory/folders/{path}|创建目录、在同一父目录内改名、删除空目录|
|PUT / DELETE memory/files/{path}|保存时提交 expected_hash，创建时可传空串。DELETE 保留路径结构移入 archive|
|GET / PUT rag/settings|读取、保存当前作品的切块与检索设置|
|POST rag/preview|传 path 和可选 settings，返回按实际策略生成的片段|
|GET rag/status、POST rag/check|读取清单和配置兼容性，显式检查还执行维度探测|
|POST rag/query|提交 query、limit、document_type、entity、entity_field，返回候选数、命中与过滤原因|
|GET rag/chunks|支持 offset、limit、source、kind 和 chunk_id，返回片段、元数据、维度及前八维|
|GET rag/metadata|统计活动集合中各业务字段的类型与片段覆盖数|

供应商异常包含 detail 和临时 debug_detail。项目文件与 RAG 操作继续采用 project_id 查询参数。模型设置为全局配置。
