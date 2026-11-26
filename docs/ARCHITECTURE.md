# 架构

Vue Router 管理写作台、历史、分类文件编辑器、RAG Studio 和工作室设置。Pinia 保存当前项目、请求状态与编辑保护。FastAPI 使用单进程和项目级可重入锁协调 SQLite、文件写入和 Chroma 切换。

## 从粗纲到上下文

项目 prompts 提供模板。Context Builder 递归读取基础世界观，并按名称、别名和关键词装入完整设定。固定内容超出字符预算时提示调整。历史事件与正式总结进入 Dense Retrieval，召回后检查来源哈希、时间线和检查点，最后结合最近有效正文及本轮粗纲。每次生成持久化该次上下文，重写沿用原快照。DeepSeek 使用有效轮次生成草稿，作者确认后保存为正式总结。

## 从事件到活动集合

项目 rag-settings.json 保存切块和检索参数。默认按事件结构切块，640 字符、零重叠、64 条每批。每个片段的向量输入包含实体名和参与者，展示文本保留原始片段。多值元数据编码成 JSON 字符串，额外的布尔字段以名称或类型加名称的哈希作为键，供 Chroma 在候选召回前精确过滤。Sentence Transformers 与 Ollama 共用批量归一化入口。新集合校验完成后原子替换 vector_db/active.json，随后清理旧集合。

查询前检查 Provider、模型和切块版本，并在 Chroma 查询前核对维度。默认检索 20 个候选、最多返回 5 条。RAG Studio 与正文生成共享索引和检索逻辑。元数据统计分页扫描，浏览器每页仅请求选中片段的向量预览。

## 模型适配

Gemini 通过模型元数据确认 ID 和采样能力，DeepSeek 使用模型列表确认账户可用 ID，再发起生成请求。模型配置与本地密钥位于 backend/.env。错误详情在返回前脱敏，仅在前端内存展示。

参考 [Gemini 模型元数据](https://ai.google.dev/api/models)、[DeepSeek Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/) 和 [Ollama Embed](https://docs.ollama.com/api/embed)。
