# 北京交通防汛短临降水智能预报预警系统

默认工作台使用北京 BJXCN 历史雷达观测，服务于交通防汛演练。用 MS_DIMNet 和 SARPolNet 现有权重进行跨域外推，按行政区、部分高速路段或网格复核未来一小时的强回波。详见 [北京演练与验证记录](docs/beijing.md) 和 [简介](INTRODUCTION.md)。

**第五章研判工作台** 面向交通防汛值班，利用两套雷达模型生成、更新和核查重点复核清单。详见 [产品需求与工作台设计](docs/chapter-5-product.md) 和 [第五章写作与功能测试方案](docs/chapter-5-evaluation.md)。

## 业务工作台

登录后进入综合态势。选择「短临预报 → 双模型同步起报」，等待两个任务完成，再到风险预警页填写复核意见。智能研判可查询“目前有哪些待办风险事件”“2025-07-05 雷达资料缺帧吗”和“生成业务交班摘要”。详见[业务模块、部署与验收](docs/operations.md)。

## 本地启动

需要 Python 3.11 或以上、Node.js 22、Windows OpenSSH 和已经配置好的服务器 SSH 登录。工作目录使用本项目根目录。部署账户和主机身份应与已经核对的 SSH 配置一致。

业务库使用 `NOWCAST_OPS_URL` 配置。本机 GreatSQL 部署需要先启动 Docker Desktop，并执行 `docker start NowcastingAgent`。未设置该变量的独立安装使用本地 operations.sqlite3。已配置 GreatSQL 时连接失败不会切换到空库。原账号、会话与图检查点保留。更新 Worker 时需同步部署 observations.py 与 dispatch.py。

1. 在项目根目录的 `.env` 配置需要使用的服务。北京演练无需和风天气。仅旧版天气接口使用 `NOWCAST_QWEATHER_HOST` 与 `NOWCAST_QWEATHER_API_KEY`。从和风天气控制台复制完整的专属域名，例如 `h2a9cf3mhs.xy.qweatherapi.com`，可带 `https://`，无需添加接口路径。DeepSeek 使用 `NOWCAST_LLM_API_KEY`，默认模型为 `deepseek-v4-flash`。已有环境变量优先。修改后重启 FastAPI。
2. 在第一个 PowerShell 窗口启动后端。

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
   ```

3. 在另一个 PowerShell 窗口启动前端。

   ```powershell
   Set-Location frontend
   npm.cmd ci
   npm.cmd run dev
   ```

4. 打开 [本地对话页面](http://127.0.0.1:3000)。首次打开时创建账号并设置至少 10 位密码，没有默认口令。请用原浏览器初始化以保留侧栏中仍有的对话。登录后默认进入综合态势，可在侧栏底部退出。详见[账号、历史迁移与接口说明](docs/access.md)。新对话直接进入防汛值班工作台，可分别启动单变量回波或双偏振强回波的历史个例。研判报告显示实际调用的模型与匹配依据。侧栏不再提供模式切换。后端的 [健康检查](http://127.0.0.1:8000/api/health) 显示 `weather_configured` 和 `llm_configured`。公共天气需要上游接口提供对应时段的数据。DeepSeek 未配置时仍可使用常见天气问法和历史回放指令。

## 管理最近对话

在侧栏点击对话右侧的「···」，可重命名或删除值班与公共天气对话。新标题限 1 至 80 个字符，保存后同步更新标题栏。删除需要二次确认，执行中的任务须等结束后再删除。删除当前对话后回到防汛值班工作台。旧天气会话保留为只读历史，刷新时不再自动恢复。

会话索引由服务端按登录账号返回，浏览器只记录上次选择的对话编号。后端 PATCH 和 DELETE 使用同一个 /api/conversations/{id} 地址。删除会清理本地会话、消息、交班快照及关联的 LangGraph 检查点，无法在应用中撤销。独立业务预报及风险处置记录、远端推理文件和已有备份保留。

## 北京交通防汛演练

先完成下方远程部署。选择北京时间 03:33 和任一模型，或输入“海淀区未来一小时会下雨吗”。追问“京藏高速沿线呢”，点击切换模型可在同一时刻重新起报。发送“推进一帧”取得下一轮观测，或“跳转到 04:03”。播放雷达图仅改变查看时刻。自动推进按每轮完成后的等待时间计时，关闭页面即停止自动提交。

值班主视图按行政区和高速路段分别排序。点选区名或高速路牌查看覆盖率和同目标对照，选桥梁后点击“研判此处”查看附近约 2 km。可标记待核实、已查看并生成交班草稿。G45 分京承和大兴两段，均只覆盖已收录部分。网格默认隐藏，可在“模型复核”中查看。详见[地图说明](docs/beijing.md)。

新会话使用 API 模式 beijing。以下旧场景仅供已有会话和显式 replay、live 模式回归。

<details>
<summary>旧数据集、公共天气和历史演示</summary>


升级时先更新本地后端并重启，再同步部署远端 Worker 的 catalog.json、infer.py、evidence.py 和 verify_initial.py。若原 Worker 已按本仓库部署，可以重复执行下方部署脚本并省略 -SettingsFile，沿用远端现有配置。已有 36×36 图层继续标为旧版块峰值，缺少分区的历史产物需要重新起报。命令“开始回放 CIKM-001”仍返回原有全图报告，可继续输入“优先复核清单”进入分区视图。

1. 发送“用 CIKM-001 开始值班，未来半小时先看两个区域”，或选择 NJU-216-000 演练双偏振监测。
2. 点击网格、复核行或柱状图查看该时点的像素数。新起报展示 101×101 或 256×256 原网格分级图，支持放大、网格开关和两轮同目标对照。播放只移动查看位置。时间按钮和名额选择复用当前推理结果。
3. 发送“推进一帧，刚才第二个怎么样了”，先绑定旧清单对象，再核对上一轮和更新清单。CIKM 在第 6 帧可问“B2 第 10 帧实况证实了吗”。跨轮比较使用共同有效像素。
4. 在最新卡片选中区域，填写可选备注，点击“待核实”或“已查看”。选择“生成交班稿”并复核后点击“确认交班”。确认结果作为会话事件保存，刷新后可读。切换个例前请先完成交班。
5. 可追问“对比 A1 和 B2，先看哪里？”“哪个网格回波最强？”“覆盖率最大在哪一帧？”“哪次预报修订最大？”“上轮哪个区域误差最大？”。查看 [SARPolNet 及雷达工作台说明](docs/radar-console.md) 和 [首版功能测试记录](docs/duty-verification.md)。

## 演示流程

| 对话 | 预期行为 |
|---|---|
| 未来一小时可能有降雨吗？ | 有当前个例就依据已有回波预报研判，否则先询问个例。回复标注每帧间隔与实际覆盖时长 |
| 就用 216 号 | 用 NJU-CPOL 双偏振个例继续回答上一轮天气问题 |
| 有哪些可用个例？ | 查看已登记的 RadarCIKM 与 NJU-CPOL 个例 |
| 开始回放 CIKM-001 | 使用 MS_DIMNet 读取 5 帧历史观测，生成 10 帧归一化单变量回波 |
| 推进一帧 | 以新到达观测重新起报，对齐目标帧比较两次预报 |
| 第 5 帧的预报和风险依据 | 读取本会话已完成的预报证据 |
| 查看最新观测或回看第 10 帧实况 | 提供已经到达且留有记录的观测统计 |
| 用三变量外推 216 号事件 | 使用 10 帧 dBZ、KDP、ZDR，生成 10 帧 dBZ |

RadarCIKM 和 NJU-CPOL 都按每帧 6 分钟计算，10 个预报帧覆盖未来 60 分钟。已有 KNMI 报告可继续读取，仍按原来的 5 分钟间隔展示。新起报和滚动推理请使用 CIKM 个例。

RadarCIKM 首次回放以初始五帧中的正回波第 95 百分位为固定阈值。SARPolNet 首版阈值为 40 dBZ。两种提示默认要求阈值覆盖比例达到有效网格的 1%，持续至少两帧。提示单位、起报帧和网格分区可追溯，地理位置待独立核实。以上为历史回放研究规则。

选模核对数据域、变量和预处理条件。RadarCIKM 单通道回波走 MS_DIMNet，输出归一化回波。NJU-CPOL 的 dBZ、KDP、ZDR 配准序列走 SARPolNet，输出物理单位 dBZ。地面降雨结论还需要降水观测或经校准的估计。 [NOAA 反射率说明](https://www.noaa.gov/jetstream/reflectivity)

</details>

## 远程部署与复核

将 `worker/settings.example.json` 复制为 `worker/settings.json`，填入两套模型的解释器、源码、权重与数据路径。部署后在本机的 `.env` 配置 `NOWCAST_SSH_HOST` 和 `NOWCAST_WORKER_PATH`。任务产物写入 Worker 的 `jobs`。

```powershell
.\scripts\Deploy-Worker.ps1 -Target radar-user@example.invalid -Folder /data/qiansen/nowcast-agent -SettingsFile worker/settings.json
```

服务器默认使用 GPU 1，推理超时为 900 秒，可在 `settings.json` 调整。任务目录保存请求、状态、推理日志、结构化证据和 `forecast.npz`。本地会话和 LangGraph 检查点保存在 `.state`。个例和权重与研究时的数据及原模型流程配套，模型权重和雷达数据需自行提供。

MS_DIMNet 需要 `nowcast` 环境、已评估的 `ckpt-26640.pt` 和配套的 `cikm.h5`。Worker 从 `test/sample_1` 等已登记序列加载当前窗口，复用原项目的中心补边、归一化和 EMA 推理，统计前裁回 101×101 的有效网格。一次回放只读取同一个 15 帧样本，当前观测截止帧之后的帧不进入推理。部署本次版本时请同步更新 Python 后端和 GPU Worker。

北京模式请将 NOWCAST_WORKER_PATH 设为 /data/qiansen/nowcast-agent/dispatch.py。模型环境需有 h5py，部署升级时可省略 -SettingsFile 以保留已有设置。

以下为旧个例回归记录。在服务器的 Worker 目录可以用对应模型环境执行 `python verify_initial.py cikm jobs/<任务编号>/forecast.npz` 复算 `CIKM-001` 首次起报。SARPolNet 的复核使用 `sarpolnet` 参数和该模型环境。滚动起报可分别检查 CIKM 截止第 5、6 帧以及 NJU-CPOL 截止第 10、11 帧。

`CIKM-001` 已通过 Agent 对话实测首次起报和推进一帧。两次均生成 10 帧预报，滚动结果对齐了 9 个共同目标帧。首窗有效网格输出为 `10 × 101 × 101`，使用原项目 CIKM 加载器复算的最大绝对差为 `0.0`。

## 本地验收

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
Set-Location frontend
npm.cmd run build
```
