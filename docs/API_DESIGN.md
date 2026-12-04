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

## 角色物品接口

路径以 `/api/inventory` 为前缀，使用通用的 `project_id` 查询参数。

|方法与路径|用途|
|---|---|
|GET /api/inventory|返回 `definitions`、`initial`、`values`、有效轮次的 `sequence` 和 `turn_id`，以及回放 `warnings`。可传 `through` 查询截至指定轮号的状态。|
|POST /definitions · PUT /definitions/{id}|创建或编辑定义。字段为 `name`、`folder_path`、`sort_order` 和 `enabled`，改名或移动保留 ID。|
|DELETE /definitions/{id}|删除无记录的物品。已有初始状态或版本记录时返回 409，可将定义停用。|
|PUT /initial/{item_id}|保存完整初始状态 `{quantity, description}`，返回回放警告。|
|GET /history|查询 `values` 和 `history`。可传 `through`、`turn_id`、`item_id`，以及 `status=active\|inactive\|archived\|all`，默认 `active`。|
|GET /versions/{generation_id}/{item_id}|返回 `active`、轮前状态 `before`、有序 `operations` 和 `revision`。|
|PUT /versions/{generation_id}/{item_id}|按请求数组顺序替换该物品的操作，每项含 `operation` 和 `value`。返回新 `revision` 及后续回放 `warnings`。|
|DELETE /versions/{generation_id}/{item_id}|清空该物品在指定版本的操作，返回新 `revision` 及后续回放 `warnings`。|

版本操作写接口要求查询参数 `expected_revision`。版本已失效、轮前状态或已保存操作变更时返回 409。数量必须为有限 JSON 数字，数量结果不可为负。描述接受原样文本，空字符串用于清空。因前序变更而无法应用的后续操作会跳过，历史行保留该操作、前后值和 `warning`。

新增或编辑物品时，可传入 `folder_path`，例如 `补给/饮品`。空字符串将物品放入「未归类」。编辑请求省略该字段时沿用当前目录。

生成正文时可在 `setting_files` 中传入 `virtual:inventory`。生成或刷新清单时，该虚拟来源计入必要上下文和上下文报告。
|PATCH memory/files/{path}|传入同目录的新 path，重命名人物文件|

写入操作接受 DIRECT、SUBTRACT、DIVIDE 作为输入方式，并转换为三种持久化操作。历史行返回状态、参数及异常原因；只有有效时间线返回可计算的前后值。

## 工作室接口

|方法与路径（相对 /api）|用途|
|---|---|
|POST settings/test/{use}|测试 `generation`、`summary`、`feedback` 或 `embedding` 的当前表单配置，返回模型、耗时、能力或维度|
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

`/api/settings` 为 `generation`、`summary` 和 `feedback` 分别保存 `*_protocol`、`*_base_url`、`*_model` 和 `*_api_key`。协议可选 `chat_completions` 或 `generate_content`。读取时以 `*_configured` 返回密钥配置状态。保存和连接测试时，空密钥沿用对应连接的已保存值。采用 Chat Completions 的生成和反馈连接可通过 `*_chat_token_limit` 选择 `max_tokens` 或 `max_completion_tokens`。

## 写作反馈

接口位于 `/api/feedback`，沿用 `project_id` 查询参数。

| 方法与路径 | 用途 |
| --- | --- |
| GET /settings · PUT /settings | 读取或保存作品级学习开关 `enabled`。开关只控制发起分析。 |
| GET /turns | 列出当前和归档正文轮次、所选版本、父链中的 AI 基准、差异状态和历史分析标记。 |
| POST /preview | 提交 `{turn_ids, author_note?}`。返回原始 Diff、选中的修改资料、基线版本 ID、完整请求的 Token 估算、阻止原因及 `fingerprint`。 |
| POST /analyses | 提交 `{turn_ids, author_note?, fingerprint}`。重新校验预览后发出一次模型请求，接收完整 Markdown。 |
| GET /analyses · GET /analyses/{id} | 列出历史，或读取建议文档 `proposed_markdown`、文档 Diff、正文版本、原始 Diff、模型响应、用量与处理状态。旧分析报告由 `archived_report` 提供。 |
| POST /analyses/{id}/review | 提交 `{decision: "confirm" \| "reject"}`。确认发布一个新版本。拒绝记录决定并保留生效版本。 |
| GET /constraints · PUT /constraints | 读取 `{current, legacy_available}`。手动保存提交 `{base_version_id, markdown}`，返回新版本。无基线时传 `null`。 |
| GET /constraints/versions · GET /constraints/versions/{id} | 列出版本元数据，或读取指定版本的完整 Markdown。 |
| POST /constraints/versions/{id}/restore | 提交 `{base_version_id}`，按目标文档内容创建新的生效版本。 |
| POST /constraints/import-legacy | 当前无版本且存在已确认旧经验时，整理一份待审核的初稿。 |

分析状态包括 `pending`、`confirmed`、`rejected`、`no_change`、`failed` 和 `legacy`。详情通过 `base_version_id` 追溯学习基线，通过 `constraint_version_id` 关联确认产生的版本或未变化时保留的版本。过期预览、重复审核及基线冲突返回 409。无有效差异、关闭分析、连接欠缺或完整请求超出输入预算时，预览给出阻止原因，提交返回 422。模型响应截断、超出文档长度上限或意外清空已有规则时，创建带 `error` 的历史记录。供应商连接错误同样保存失败记录，并返回相应错误码。

旧版记录和反思总结仍可查看。已有总结文件可编辑或归档，旧记录在打开详情或文件列表时补齐总结。归档后返回空的 `summary_file` 和 `summary_text`，原始结果仍在 `archived_report.analysis_summary`。

工作室 `/api/settings` 的 `feedback_token_budget` 和 `feedback_max_output_tokens` 控制反馈每次请求的预算及输出预留。正文快照以 `作者写作约束` 保存注入的 Markdown，并以 `作者写作约束版本 ID` 保存版本 ID。
