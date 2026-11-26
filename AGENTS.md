# TaleThread 工程约定
后端负责写作、时间线、记忆和检索。前端通过 /api 调用。所有服务绑定 loopback。
每个 Generation 不可变，只有 Turn 的选中指针可变。修改旧轮次必须使受影响的检查点失效。
模型密钥仅存于 backend/.env。测试使用临时数据目录和可替换的模型适配器。
完成业务修改后运行 backend/tests、前端类型检查与构建，并更新 PROJECT_STATUS.md。
