# 数据模型与时间线

每个项目在打开数据库时使用同一迁移事务创建以下角色属性表，并为 Generation 建立轮次与版本的联合唯一索引。

|表|内容与约束|
|---|---|
|attribute_definitions|稳定 ID、项目内唯一名称、说明、显示顺序与启用状态|
|character_profiles|人物 ID、文件路径、文件系统标识与归档状态。每个路径最多绑定一个活动人物|
|character_initial_attributes|人物和属性为联合主键，值使用 JSON 保存。没有记录表示未配置|
|character_attribute_changes|按正文版本、人物、属性和操作顺序唯一，外键校验版本所属轮次。保存原始 SET、DELTA 或 MULTIPLY 参数|

修改初始值或选择其他正文版本后，下次查询即时回放，无需更新后续操作。失效版本和归档轮次保留操作参数。动态上下文来源保存在已有的 Generation.context_report JSON 中。

## 角色物品

旧作品首次打开数据库时，由现有初始化事务增量创建以下表。每部作品的 `database/novel.db` 保存一份主角清单，现有离线备份会复制整个数据库。

|表|字段与约束|
|---|---|
|item_definitions|稳定的 `id`、作品内唯一的 `name`、`folder_path`、`sort_order`、`enabled`|
|inventory_initial_items|以 `item_id` 为主键，`quantity` 为 JSON 数字，`description` 为文本。缺省状态为数量 0 和空描述|
|inventory_item_changes|以 `generation_id`、`item_id`、`operation_order` 为联合主键，`turn_id` 必须与版本匹配。`operation` 支持 `SET_QUANTITY`、`DELTA_QUANTITY`、`SET_DESCRIPTION`，`value` 为 JSON 数字或文本|

数量与描述独立回放。停用保留状态和历史，并将物品排除在写作上下文之外。已有初始状态或任意版本操作的物品定义不能删除。归档及未选版本记录仍可查询，其前后值以当前有效时间线的轮前状态为起点独立计算。数量 API 使用有限 JSON 数字，浏览器 JavaScript 数字的整数精度范围为安全整数。

`folder_path` 使用 `/` 分隔目录层级，空字符串表示未归类。旧库自动添加该列，以空字符串初始化原有记录。目录从物品路径及其上级路径推导，移动目录归属只更新定义中的路径字段。

选入的清单段保存于 `Generation.context_snapshot`，其 `Generation.context_report` 来源记录使用 `source: virtual:inventory` 和 `source_type: dynamic_inventory`。重写创建新快照，以该轮轮前状态重建该段。
项目 ID 是路径安全的标识，每个项目拥有自己的 database/novel.db。项目名通过项目清单保存。
|实体|关键字段|约束|
|---|---|---|
|Turn|id、sequence、outline、selected_generation_id、status、created_at|仅活动时间线上的序号唯一；首次生成成功才纳入计数|
|Generation|id、turn_id、version、parent_id、kind、outline、revision_prompt、output_text、context_snapshot、model_name、created_at|同一轮版本号唯一；正文和当时的大纲不可变|
|Checkpoint|id、start_sequence、covered_through_sequence、covered_through_turn_id、source_fingerprint、source_versions、summary_content、draft_file、created_at、status|每段记录有序 Turn/Generation 配对；有效检查点构成连续前缀|
创建待写轮次时保留粗纲。生成、选择新版本和旧总结失效在同一事务提交。重新生成可以修改大纲，每一版本保留独立大纲。选回旧版会同步恢复大纲。
总结指针由最后一个有效检查点推导。回滚归档后续轮次，旧序号可以在新时间线上重新使用；永久标识不同。修改旧版使覆盖该位置及之后的检查点全部失效。
总结原件保存在数据库，用户可在文件中编辑草稿。归档和过期草稿可查阅，均不自动进入检索。

memory_revisions 按项目内相对路径记录人工维护的记忆文件哈希、关联的时间线位置及过期状态。发生回滚或替换旧定稿前先识别外部编辑。检索、精确匹配和重建索引都会检查来源状态。带 source_checkpoint 的文件直接跟随对应检查点。更改文件或确认保存可以重新采用无来源标记的设定。

项目级 rag-settings.json 与 vector_db/active.json 分别记录期望配置和已建索引。活动清单包括 collection、indexed_at、documents、chunks、provider、model、dimension、chunking_version。旧清单在首次手动重建后升级。SQLite 表结构沿用原版本。
