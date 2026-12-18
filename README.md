# MatPilot

本地优先的材料数据与智能工具平台，提供 Web 工作台、Windows 桌面应用，以及供 LLM 客户端调用的 MCP 工具。

当前源码版本：**1.5.0**。macOS、Linux 的构建配置已提供，尚未实机验证。各版本验收情况见验证记录。

![硅晶胞视图](docs/images/structure.png)

## 功能

- V1.5 研究助手：兼容 Chat Completions 的 API 服务、本机 Ollama、数据范围选择、发送预览、逐次工具审批和真实结果回链。没有模型也能使用原有工作台。
- Windows 系统凭据或会话内存保存 API Key，不写入 SQLite 或备份；不支持的系统凭据环境退回会话模式。
- 数据库版本迁移与升级前快照、材料回收站、带 SHA256 清单的备份、恢复到独立目录。
- LAMMPS 持久化串行队列、幂等提交、跨进程取消标记；重启中断不自动重算。

V1.5 配置、审批规则和已知边界见 [研究助手说明](docs/v1.5-guide.md)。真实云端/本地模型联调仍待用户提供服务；自动验收使用明确标识的模拟服务，不能作为模型科研能力验证。

- 材料与研究项目管理，SQLite 存储，原始文件和操作记录追踪。
- CIF 等结构导入，CIF/POSCAR/XYZ/LAMMPS-data 导出与超胞构建。
- 三维晶胞查看、XRD 粉末衍射模拟、两列光谱分析。
- 材料对比、只读 SQL 检索、分析结果与 HTML 报告导出。
- 数据备份、Materials Project 查询与本地 MCP 工具。
- 一键示例工作流、带操作入口的空状态，以及跨页面保持的材料选择。
- 多文件、文件夹和拖拽导入；逐文件校验、失败隔离和成功记录跳过。
- XRD 自定义波长、Cu Kα1/Kα2 单线、恒定高斯展宽、实验谱叠图及来源快照。
- XRD 结果送入光谱分析；PNG/SVG 科学图导出，可设毫米尺寸、DPI 和字号。
- 单调拉伸 CSV 分析：弹性区间拟合、偏移屈服、抗拉强度和末端应变，保存原始数据与分析记录。
- 晶体创建、原子编辑、空位/替位/间隙、标准晶胞、Miller 切面与周期几何测量。
- 受限单元素金属的 ASE EMT 固定胞弛豫演示，保存能量/力轨迹和收敛状态。
- VASP、Quantum ESPRESSO、LAMMPS EAM/alloy 输入草稿与 ZIP 导出。
- 本机 LAMMPS 外部进程运行：静态能量、固定胞最小化、取消/超时、日志、力收敛、末态结构回读与输入/输出档案。
- XRD 单相固定强度轮廓拟合：Gaussian / Lorentzian / pseudo-Voigt、零点偏移、恒定峰宽、线性/常数背景、残差、等权 Rp/Rwp 与图表导出。不是 Rietveld 精修。
- 分析记录复核链：复核包 ZIP 导出（冻结参数、原始数据、结构快照、逐文件 SHA256 清单）、一键复现校验（逐字段容差比对、篡改差异定位、软件版本核对）与跨机器导入复算。导入时验证路径安全和原始数据哈希，仅使用包内数据；XRD/轮廓拟合/拉伸/光谱可自动复算，真实引擎任务不自动重跑。复现一致不等于科学结论正确，版本差异提示不等于自动根因归因。

V1.4 使用步骤与科学边界见 [工作流说明](docs/v1.4-guide.md)。LAMMPS 是独立外部软件，须自行安装并提供适用的 EAM/alloy 势文件；不执行任意用户脚本。

Materials Project 查询需要网络连接和自己的 API 密钥。演示晶体、合成光谱不属于实验数据；软件不包含 DFT 引擎，也不会计算真实第一性原理带隙。

## 运行

需要 Python 3.12。以下命令在仓库根目录执行：

```sh
python -m venv .venv
```

Windows 激活环境：

```powershell
.venv\Scripts\Activate.ps1
```

macOS/Linux 激活环境：

```sh
. .venv/bin/activate
```

桌面模式：

```sh
python -m pip install -r requirements-desktop.txt
python desktop_entry.py
```

Web 模式：

```sh
python -m pip install -r requirements.txt
python launch.py --browser
```

仅启动本地服务：

```sh
python launch.py --no-browser --port 8765
```

服务仅监听 `127.0.0.1`；默认端口被占用时尝试后续端口，实际地址见启动输出。桌面模式关闭窗口时停止本次启动的服务。

## 桌面依赖

| 系统 | 窗口引擎 | 状态 |
| --- | --- | --- |
| Windows 10/11 x64 | Microsoft Edge WebView2 | 已验证独立应用 |
| macOS Apple Silicon / Intel | 系统 WKWebView | 待对应机器构建、验证 |
| Ubuntu 22.04+ x64 | Qt6 WebEngine | 待对应机器构建、验证 |

Windows 需要 [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。Linux 可能需要额外安装 `libegl1`、`libopengl0`、`libgl1`、`libxcb-cursor0`、`libxkbcommon-x11-0`、`libnss3`、`libasound2` 等系统库，具体以发行版为准。

## 数据

默认目录为：

- Windows：`%LOCALAPPDATA%/MatPilot`
- macOS：`~/Library/Application Support/MatPilot`
- Linux：`${XDG_DATA_HOME:-~/.local/share}/matpilot`

`--data` 可指定目录，优先于 `MATPILOT_DATA` 环境变量。在“系统与备份”中可核对实际位置。备份恢复时先关闭软件，把备份解压到新目录，再用 `--data` 指向该目录。不要同时用多个版本编辑同一个数据库。

原 V1.0 便携版默认数据在旧交付目录的 `application/data`。本版本不自动迁移它。
桌面原生导出单文件上限为 96 MiB；更大导出可使用 Web 模式。

## MCP

```sh
python launch.py --mcp --data /absolute/path/to/data
```

在“MCP 工具”页面下载连接配置。Windows 成品中的 MCP 使用带控制台的 `MatPilot.exe`；不要把它换成无控制台的 `MatPilotDesktop.exe`。移动程序后重新下载配置。

## 测试与构建

```sh
python -m pip install -r requirements-desktop.txt -r requirements-dev.txt
python -m pytest -q
python scripts/build_desktop.py
python scripts/smoke_packaged.py release
```

浏览器验收脚本为 `scripts/smoke_browser.cjs`，需要 Node.js、Playwright、Sharp 和 Microsoft Edge。先以独立测试数据目录启动本地服务，再设置 `MATPILOT_TEST_URL` 指向该服务并运行脚本；脚本会新增示例、分析和测试导入记录，不应针对真实研究数据库运行。`MATPILOT_PLAYWRIGHT`、`MATPILOT_SHARP` 可指定已有模块路径。

在各目标系统上分别构建，Windows 构建不能直接产出 Mac/Linux 可执行文件。构建输出位于 `release/`。
仓库提供 `.github/workflows/desktop.yml`，可在 Actions 页面手动运行 Windows、Linux、Mac ARM/Intel 构建。流程尚未远程运行，不代表各平台已通过验收；运行可能使用账号的 Actions 配额。
Windows 依赖快照为 `requirements-lock-windows.txt`；跨平台安装使用 `requirements-desktop.txt`。

## 文档与许可

- [架构说明](docs/architecture.md)
- [V1.2 使用说明](docs/v1.2-guide.md)
- [V1.3 建模工作台](docs/v1.3-guide.md)
- [Materials Studio 功能对照与架构](docs/materials-studio-coverage.md)
- [需求与分阶段路线](docs/product-roadmap.md)
- [验证记录](docs/validation.md)
- [许可范围](LICENSING.md)
- [开发过程](DEVELOPMENT.md)

本项目尚未选择项目级开源许可证。第三方组件保留各自许可证，见 `third-party-licenses/` 和 `matpilot/static/vendor/`。

## 软件著作权登记

本软件 V1.5.0 已完成计算机软件著作权登记。登记不改变上述许可状态。
