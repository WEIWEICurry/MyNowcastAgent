# 短临雷达回波风险研判 Agent

项目的核心是用两套自研模型回答未来一小时的雷达回波研判问题。现有历史回放模拟观测逐帧到达，由远程服务器调用与个例匹配的雷达模型做滚动外推。项目也可通过中文对话查和风天气、比较户外出发时段。FastAPI 和 LangGraph 负责会话与任务调度。

目标用户、模型工作台的后续交付与论文验证方案见 [天气 Agent 设计](docs/weather-agent.md)。

## 本地启动

需要 Python 3.11 或以上、Node.js 22、Windows OpenSSH 和已经配置好的服务器 SSH 登录。工作目录使用本项目根目录。部署账户和主机身份应与已经核对的 SSH 配置一致。

1. 在项目根目录的 `.env` 配置需要使用的服务。真实天气使用 `NOWCAST_QWEATHER_HOST` 与 `NOWCAST_QWEATHER_API_KEY`。从和风天气控制台复制完整的专属域名，例如 `h2a9cf3mhs.xy.qweatherapi.com`，可带 `https://`，无需添加接口路径。DeepSeek 使用 `NOWCAST_LLM_API_KEY`，默认模型为 `deepseek-v4-flash`。已有环境变量优先。修改后重启 FastAPI。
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

4. 打开 [本地对话页面](http://127.0.0.1:3000)。首次访问默认进入「雷达研判」，可分别启动单变量回波或双偏振强回波的历史个例。研判报告显示实际调用的模型与匹配依据。点击「公共天气」可查和风天气。后端的 [健康检查](http://127.0.0.1:8000/api/health) 显示 `weather_configured` 和 `llm_configured`。公共天气需要上游接口提供对应时段的数据。DeepSeek 未配置时仍可使用常见天气问法和历史回放指令。

## 演示流程

真实天气可问“南京明天几点最热？”或“南京，户外活动 20 分钟，现在出发还是等 30 分钟？”。出发比较使用查询地点代表点的分钟级预报，卡片展示候选时段、完整度、降水时点和来源。

切换到历史回放，以前的会话仍可读取。

| 对话 | 预期行为 |
|---|---|
| 未来一小时可能有降雨吗？ | 有当前个例就依据已有回波预报研判，否则先询问个例。回复标注每帧间隔与实际覆盖时长 |
| 就用 216 号 | 用 NJU-CPOL 双偏振个例继续回答上一轮天气问题 |
| 有哪些可用个例？ | 查看已登记的 KNMI 与 NJU-CPOL 个例 |
| 开始回放 KNMI-001 | 使用 6 帧历史观测，生成 12 帧归一化单变量回波 |
| 推进一帧 | 以新到达观测重新起报，对齐目标帧比较两次预报 |
| 第 5 帧的预报和风险依据 | 读取本会话已完成的预报证据 |
| 查看最新观测或回看第 10 帧实况 | 提供已经到达且留有记录的观测统计 |
| 用三变量外推 216 号事件 | 使用 10 帧 dBZ、KDP、ZDR，生成 10 帧 dBZ |

KNMI 每帧 5 分钟，12 个预报帧覆盖未来 60 分钟。NJU-CPOL 每帧 6 分钟，10 个预报帧同样覆盖未来 60 分钟。

KNMI 首次回放以初始六帧中的正回波第 95 百分位为固定阈值。Work2 首版阈值为 40 dBZ。两种提示默认要求阈值覆盖比例达到有效网格的 1%，持续至少两帧。提示单位、起报帧和网格分区可追溯，地理位置待独立核实。以上为历史回放研究规则。

选模核对数据域、变量和预处理条件。KNMI 单通道回波走 DiffCast–SimVP，输出归一化回波。NJU-CPOL 的 dBZ、KDP、ZDR 配准序列走 Work2，输出物理单位 dBZ。两个模型的输入和输出适用范围不同。地面降雨结论还需要降水观测或经校准的估计。[NOAA 反射率说明](https://www.noaa.gov/jetstream/reflectivity)

## 远程部署与复核

将 `worker/settings.example.json` 复制为 `worker/settings.json`，填入两套模型的解释器、源码、权重与数据路径。部署后在本机的 `.env` 配置 `NOWCAST_SSH_HOST` 和 `NOWCAST_WORKER_PATH`。任务产物写入 Worker 的 `jobs`。

```powershell
.\scripts\Deploy-Worker.ps1 -Target radar-user@example.invalid -Folder /home/radar-user/.local/share/nowcast-agent -SettingsFile worker/settings.json
```

服务器默认使用 GPU 1，推理超时为 900 秒，可在 `settings.json` 调整。任务目录保存请求、状态、推理日志、结构化证据和 `forecast.npz`。本地会话和 LangGraph 检查点保存在 `.state`。个例和权重与研究时的数据及原模型流程配套，模型权重和雷达数据需自行提供。

首轮在真实 GPU 上验证了 KNMI 观测截止帧 6、7 和 NJU-CPOL 截止帧 10、11。首窗与归档入口的张量最大绝对差分别为 0 和约 `3.43e-5 dBZ`。服务器的 `verify_initial.py` 可用原环境复算首个窗口，供论文实验复核。

## 本地验收

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
Set-Location frontend
npm.cmd run build
```
