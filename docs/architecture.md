# 架构

MatPilot 的浏览器界面与桌面界面使用相同的 HTML、JavaScript 和 CSS，材料计算和数据访问也共享同一服务层。

```mermaid
flowchart TD
    Desktop[pywebview 原生窗口] --> UI[HTML / JavaScript / CSS]
    Browser[普通浏览器] --> UI
    UI --> HTTP[FastAPI 本地 HTTP 服务]
    LLM[MCP 客户端] --> MCP[stdio MCP 服务]
    HTTP --> Services[材料服务层]
    MCP --> Services
    Services --> Science[pymatgen / ASE / SciPy]
    Services --> Store[SQLite / 原始文件]
    Services --> MP[Materials Project API]
    HTTP --> Assistant[研究助手 / 范围与审批]
    Assistant --> Provider[兼容 API / Ollama]
    Provider --> Keys[系统凭据 / 会话内存]
    Assistant --> Services
    MCP --> Approval[写操作审批请求]
    Approval --> Assistant
    Services --> Queue[LAMMPS 持久化串行队列]
    Queue --> Engine[受限本机 LAMMPS 进程]
    Queue --> Store
```

## 入口和生命周期

`launch.py` 支持浏览器、本地 HTTP 和 MCP 模式。`desktop_entry.py` 默认进入原生桌面模式。
`matpilot/desktop.py` 在后台线程运行本地 HTTP 服务，在主线程运行原生窗口事件循环；关闭窗口后请求服务退出。
窗口启动前先检查服务就绪状态，端口冲突时重新选择本地端口。

## 结构与计算

`science.py` 负责结构解析、摘要、转换、超胞与光谱等计算；`services.py` 组织用户操作并记录结果。
Three.js 提供三维结构显示，Chart.js 绘制谱图和统计图。前端依赖随源码提供，无需从 CDN 加载。

V1.2 的 `research.js` 组织 XRD 对比、科学图导出和拉伸工作台；`importer.js` 维护逐文件校验/导入队列。页面之间传递材料编号，计算结果通过分析编号重新打开。修改输入后使导出失效，避免把旧计算结果作为新参数结果下载。

`measurements.py` 负责带单位和弹性区间约束的拉伸分析；`figures.py` 使用 Matplotlib 从持久化快照生成 PNG/SVG，浏览器与原生桌面复用导出接口。图形渲染加锁以避免并发 Matplotlib 状态互扰。XRD 原始对比文本保存在分析参数中，试验 CSV 和光谱原文另存 `originals/`，进入现有备份范围。

下一阶段的性能、热分析和显微/成分模块见 [产品路线](product-roadmap.md)。V1.2 保持现有 schema 1，未引入尚未使用的协作或仪器数据表。

## 本地数据

V1.5 的 `store.py` 使用 SQLite 保存材料、项目、分析和日志，数据库版本为 schema 4。原始导入文件单独保存。
`runtime.py` 根据平台选择用户数据目录，避免把研究数据写进 macOS 应用包或系统安装目录。

`migrations.py` 用进程锁串行化启动迁移，旧库升级前生成 SQLite 快照，迁移事务失败回滚，未知版本拒绝写入。材料通过 `deleted_at` 进入回收站，永久删除不清理原始文件。`backups.py` 校验清单、路径和数据库，只恢复到独立目录。

## V1.5 助手边界

`providers.py` 处理显式模型配置、能力探测和有界请求；`credentials.py` 把 API Key 放在操作系统凭据库或会话内存，不进入 SQLite。默认研究上下文只取选定记录的摘要，不上传整个数据库。

`assistant.py` 保存会话、授权编号、请求预览、待批工具和审计。乐观版本号防止重复确认。模型请求和每个工具调用分别审批，工具名称、参数、记录范围均由后端校验；结果通过实际分析编号回链。会话中断不自动重发或重算。

`jobs.py` 通过每数据目录的独占进程锁执行 LAMMPS FIFO 队列。提交记录含结构、引擎和势文件哈希；幂等键限制重复提交，取消标记保存在 SQLite，支持跨进程请求。短计算仍同步执行，XRD 拟合沿用单任务锁。该队列不是通用 HPC 调度器。

内置助手的数据范围不构成对外部 MCP 客户端的沙箱；外部只读工具仍按其工作区配置访问数据。MCP 写入/计算返回本地审批请求，不能自行批准。严格本地模式会禁用 MP 请求，但对 Ollama 云禁用配置的确认不等于系统级断网认证。

## 桌面导出

Web 模式使用浏览器下载；桌面模式通过 pywebview 桥接打开原生另存为对话框，再写入用户选中的路径。
桌面导出限制单文件大小，防止桥接时产生过大的内存占用。

## 打包

PyInstaller 将 Python 运行时、科学计算依赖、前端文件和桌面窗口依赖一起打包。
Windows 同时提供 GUI 和控制台入口，以保留 MCP stdio 能力。Mac 使用 .app，Linux 使用原生目录包。
macOS/Linux 的配置尚需目标系统实际构建和 GUI 验证。
