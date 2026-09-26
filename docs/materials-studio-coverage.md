# Materials Studio 功能对照与实现路线

核对日期：2026-09-26。MatPilot 当前实现：V1.4.0。下表为 V1.3 基线；V1.4 增量是本机 LAMMPS EAM/alloy 的真实静态/固定胞最小化及回读，以及 XRD 单相轮廓拟合与残差导出，见 [V1.4 说明](v1.4-guide.md)。不含 QE/VASP 执行或 Rietveld。

目标是覆盖材料研究工作流，不承诺与 Materials Studio 全部求解器等效。只有具备操作界面、输入校验、真实计算或明确的引擎接口、保存导出和可复核测试的能力才标为已实现。

已阅读用户提供的 [CSDN 专栏](https://wenku.csdn.net/column/7n25x9m5ah) 可见内容。页面标注 AIGC，作为需求主题来源，科学方法与 API 以官方文档为准。模块分类参照 [BIOVIA 官方介绍](https://www.3ds.com/products/biovia/materials-studio) 与 [官方模块说明](https://www.3ds.com/fileadmin/PRODUCTS-SERVICES/BIOVIA/PDF/MATERIALS-SCIENCE-MODELING-SIMULATION-BIOVIA-MATERIALS-STUDIO-PRODUCT-DESCRIPTIONS.pdf)。模块说明是历史资料，实际产品能力随版本变化。

## 功能清单

| 能力组 | 目标能力 | V1.3 状态 | 后续方案与验收 |
| --- | --- | --- | --- |
| Visualizer / 晶体 | 晶胞、空间群与不等价原子建模 | 已实现 | 原型库和 Wyckoff 位点选择 |
| Visualizer / 原子 | 坐标编辑、替位、增删 | 已实现 | 3D 点选、多选和撤销栈 |
| Visualizer / 几何 | 距离与键角 | 已实现周期最小镜像、编号选择 | 交互标尺、二面角、镜像显示 |
| 晶胞 | 六参数、超胞、标准原胞/常规胞 | 已实现 | 任意整数矩阵超胞、取向变换 |
| 表面 | Miller 切面、层厚、真空、终止偏移 | 已实现指定终止面 | 枚举终止面、极性检查、固定底层 |
| 缺陷 | 空位、单原子替位与间隙 | 已实现指定位置构型 | 对称不等价枚举、电荷态和形成能修正 |
| 分子 | 键级、SMILES、构象 | 待开发 | RDKit + ASE，区分非周期分子和晶体 |
| 纳米结构 | 纳米管、石墨烯、团簇 | 待开发 | ASE 构建器；手性、边界和终止验证 |
| 异质结 | 界面匹配与构建 | 待开发 | pymatgen 界面匹配，报告失配、应变和母结构 |
| Forcite 类优化 | 势能最小化、收敛轨迹 | 部分实现：EMT / FIRE 单元素金属演示 | LAMMPS 势适配、可变胞、力和应力 |
| DFT 输入 | VASP / Quantum ESPRESSO | 已实现静态/固定胞弛豫草稿 | 赝势核对、磁性/电荷、收敛扫描；当前未运行 DFT |
| CASTEP / DMol3 | 商业引擎集成 | 未集成 | 用户合法安装后适配，不分发商业引擎或参数库 |
| DFTB+ | 紧束缚 | 待开发 | 引擎与 Slater-Koster 参数适用性检查 |
| DFT 运行 | 能量、力、应力、可变胞优化 | 待开发 | QE/CP2K/VASP 任务运行和真实结果解析 |
| 电子结构 | 能带、总 DOS、投影 DOS | 待开发 | 费米能对齐、自旋通道、高对称路径及收敛 |
| 电荷分析 | 电荷密度、差分密度、ELF、轨道 | 待开发 | Cube/CHGCAR 与等值面；差分前校验晶格与网格 |
| 光学 | 介电、吸收、折射率 | 待开发 | 解析真实响应结果、单位和张量 |
| 声子 / 光谱预测 | 声子、IR/Raman/NMR | 待开发 | phonopy 和实际力常数；各响应需对应引擎支持 |
| MD 输入 | LAMMPS 数据与脚本 | 部分实现：EAM/alloy 静态/最小化 | NVE/NVT/NPT、势验证、重启和轨迹 |
| MD 运行 | 动力学与实时日志 | 待开发 | 后台队列、停止/超时、资源限制和引擎探测 |
| 轨迹分析 | 播放、RDF、MSD、扩散 | 待开发 | ASE/MDAnalysis，周期展开、多时间原点与拟合区间 |
| 传输性质 | 黏度、热导、电导 | 待开发 | 相关函数/非平衡方法，收敛与统计误差 |
| Amorphous Cell | 混合装箱与密度控制 | 待开发 | Packmol + 力场，碰撞检查、随机种子、平衡化 |
| 聚合物 | 重复单元、链长、立构、交联 | 待开发 | RDKit + 专用构建流程，价态、端基和转化率 |
| Blends / Synthia 类 | 相容性和高分子物性 | 待开发 | 模型适用范围、参数来源、误差；不宣称复现专有算法 |
| 吸附 | 位点、GCMC、等温线 | 待开发 | pymatgen 位点 + RASPA 等引擎，一致能量参照 |
| 反应 / 势垒 | NEB 与过渡态 | 待开发 | ASE NEB + 有效计算器，端点映射、路径力和鞍点验证 |
| Reflex / XRD | hkl、展宽、实验叠图 | 已实现基础模拟与恒定高斯展宽 | Kα 双线、尺寸/应变、织构和批量模拟 |
| Reflex 精修 | 指标化、Rietveld、多相定量 | 待开发 | GSAS-II 等成熟引擎、残差和不确定性 |
| Polymorph / Morphology | 晶型与形貌 | 待开发 | 结构搜索/排序、表面能/Wulff，需适用势或 DFT |
| Mesocite / MesoDyn | 粗粒化、DPD、介观 | 待开发 | LAMMPS/HOOMD，映射方案和参数可追溯 |
| PhaseField / 多尺度 | 相场、CALPHAD、FEM | 待开发 | 成熟求解器，数据库授权、尺度与单位可核对 |
| 相稳定性 | 凸包、反应能、Pourbaix | 待开发 | pymatgen，一致参考态，不混用不兼容能量 |
| 弹性 / 热学 | 弹性张量、状态方程、热膨胀 | 待开发 | 应变/体积扫描、稳定性判据和拟合误差 |
| 自动化 | Python、MCP、高通量 | 部分实现：共享 API、11 个 MCP 工具 | jobflow/AiiDA、任务生命周期与批量重试 |
| 可视化 | 3D、谱图、报告 | 已实现基础结构图、PNG/SVG 谱图、HTML 报告 | 轨迹动画、电荷等值面、批量报告 |
| 数据管理 | 项目、本地库、备份、溯源 | 基础能力及建模母结构快照已实现 | 回收站、恢复向导、查询构建器、缓存 |

## 交付次序

1. V1.3：本轮交付建模工作台、受限 EMT 演示、三种计算输入包、来源记录及测试。
2. V1.4：已完成单任务 LAMMPS 配置、运行、日志、取消、结果解析和铜体系基准。后续为多任务队列、Quantum ESPRESSO 与更广的势模型验证。
3. 结果工作台：能带/DOS/电荷密度、MD 轨迹/RDF/MSD、参数收敛测试。
4. 专业建模：分子与高分子、无定形装箱、吸附、异质结、NEB；逐项绑定真实引擎和基准。
5. 深化物性：精修、声子/光学、热力学、相图和多尺度。

此前的压缩/弯曲、硬度、疲劳、蠕变、DSC/TGA/TMA、显微图像、EDS/XPS、Raman/FTIR 仍保留在 [产品路线](product-roadmap.md)，本轮没有将它们标为完成。

## 架构

```mermaid
flowchart TD
    UI[Web 与跨平台桌面共享界面] --> API[FastAPI 校验接口]
    MCP[MCP 工具] --> S[共享服务与建模操作]
    API --> S
    S --> M[pymatgen / ASE 结构与几何]
    S --> E[计算器适配]
    E --> EMT[内置 EMT 演示]
    E --> I[VASP / QE / LAMMPS 输入包]
    I -. 后续任务队列 .-> R[外部引擎执行与结果解析]
    S --> DB[SQLite 材料与分析记录]
    DB --> P[母结构快照 / 参数 / 哈希 / 版本]
    R -. 后续 .-> DB
```

V1.3/V1.4 复用 schema 1。编辑保存为新材料，母结构快照和操作存入 analyses；V1.4 的单任务状态、输入输出与日志也存于 analyses，势文件按哈希存入 originals。原备份覆盖这些记录，不需要改变已有表结构。“输入已生成”不等于“计算成功”。

## 实现依据

- [pymatgen 结构与表面 API](https://pymatgen.org/pymatgen.core.html)：晶体、标准胞、SlabGenerator。
- [ASE EMT 官方说明](https://ase.gitlab.io/ase/ase/calculators/emt.html)：演示/测试用，标准金属为 Al、Cu、Ag、Au、Ni、Pd、Pt；本软件进一步限定单元素体系。
- [Quantum ESPRESSO 输入规范](https://www.quantum-espresso.org/Doc/INPUT_PW.html)：SCF/relax；软件将波函数截断能从 eV 转为 Ry。
- [LAMMPS EAM 规范](https://docs.lammps.org/pair_eam.html)：元素与原子类型映射、势文件适用性。

输入包的格式回读验证不等于外部引擎运行或参数收敛。Windows 成品与其他平台源码共享逻辑，macOS/Linux 仍需对应系统构建及验证。
