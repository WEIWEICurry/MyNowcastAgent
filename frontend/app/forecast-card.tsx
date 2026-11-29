"use client";

import { useState } from "react";

type EchoEvidence = {
  peak: number | null;
  coverage: number | null;
  region: string | null;
};

type ForecastFrame = EchoEvidence & {
  lead: number;
  target_frame: number;
};

export type StructuredForecast = {
  case_id: string;
  cutoff: number;
  frame_interval_minutes?: number;
  model_input?: { label: string; domain: string; channels: string[]; history: number };
  version: string;
  unit: string;
  threshold: number | null;
  status: string;
  risk_window: { start: number; end: number; region: string | null } | null;
  summary: string;
  comparison: string | null;
  rule: string | null;
  scope: string | null;
  focus_lead: number | null;
  recommendation: string;
  reused: boolean;
  observation: EchoEvidence;
  frames: ForecastFrame[];
};

const noEvidence = "缺少证据";

function percent(value: number | null) {
  if (value === null) return noEvidence;
  if (value > 0 && value < 0.00005) return "<0.01%";
  return `${(value * 100).toFixed(2)}%`;
}

function peakText(value: number | null, unit: string) {
  return value === null ? noEvidence : value.toFixed(unit === "dBZ" ? 2 : 3);
}

export default function ForecastCard({ data, llm }: { data: StructuredForecast; llm?: boolean }) {
  const { frames, observation, model_input: input, focus_lead: focus, risk_window: window } = data;
  const maxCoverage = frames.reduce<ForecastFrame | null>((best, frame) =>
    frame.coverage !== null && frame.coverage > (best?.coverage ?? -1) ? frame : best, null);
  const maxPeak = frames.reduce<ForecastFrame | null>((best, frame) =>
    frame.peak !== null && frame.peak > (best?.peak ?? -Infinity) ? frame : best, null);
  const [selectedLead, selectLead] = useState(
    focus ?? (maxCoverage?.coverage ? maxCoverage.lead : maxPeak?.lead) ?? frames[0]?.lead,
  );
  const selected = frames.find((frame) => frame.lead === selectedLead);
  const focused = frames.find((frame) => frame.lead === focus);
  const interval = data.frame_interval_minutes;
  const leadLabel = (lead: number) => interval ? `+${lead * interval} 分钟` : `+${lead} 帧`;
  const axisMax = Math.max(1, Math.ceil(((maxCoverage?.coverage ?? 0) * 100) - 1e-8));
  const unit = data.unit === "dBZ" ? "dBZ" : "归一化强度";
  const statusClass = ["首次触发", "持续关注"].includes(data.status) ? "risk-active" : "";
  const thresholdLabel = data.threshold === null ? "阈值缺失" :
    data.unit === "dBZ" ? `阈值 ≥ ${data.threshold} dBZ` : `阈值 ≥ ${data.threshold.toFixed(3)}（归一化）`;
  const region = window?.region ? `主要位于${window.region}。` : "";
  const summary = window
    ? `${leadLabel(window.start)}至 ${leadLabel(window.end)}的 ${window.end - window.start + 1} 个预报时点连续满足关注条件。${region}`
    : data.summary;

  return (
    <section className="forecast forecast-report" aria-label="结构化回波研判">
      <header>
        <div className="forecast-head">
          <h2>{focus ? `${leadLabel(focus)}回波预报` : data.unit === "dBZ" ? "强回波研判" : "相对高回波研判"}</h2>
          <span className={`risk ${statusClass}`}>{data.status}</span>
        </div>
        <div className="forecast-meta">
          <span>{data.case_id} · 第 {data.cutoff} 帧起报 · {frames.length} 个预报帧</span>
          {interval && <span>未来 {frames.length * interval} 分钟 · 每帧 {interval} 分钟</span>}
          {data.reused && <span>复用已有预报</span>}
        </div>
        {input && <p className="forecast-model">
          <strong>{input.label}</strong>
          <span>匹配 {input.domain} · 连续 {input.history} 帧 {input.channels.join("、")}</span>
        </p>}
      </header>

      {data.scope && <p className="forecast-scope">{data.scope}</p>}
      <p className="forecast-summary">{summary}</p>

      <dl className="forecast-metrics">
        <div>
          <dt>{focused ? `${leadLabel(focused.lead)}覆盖` : "预报最大覆盖"}</dt>
          <dd>{percent(focused ? focused.coverage : maxCoverage?.coverage ?? null)}</dd>
          <small>{focused ? `目标第 ${focused.target_frame} 帧` :
            maxCoverage?.coverage ? leadLabel(maxCoverage.lead) : maxCoverage ? "各有效帧均为零" : "—"}</small>
        </div>
        <div>
          <dt>{focused ? `${leadLabel(focused.lead)}回波峰值` : "预报回波峰值"}</dt>
          <dd>{peakText(focused ? focused.peak : maxPeak?.peak ?? null, unit)}</dd>
          <small>{!focused && maxPeak ? `${leadLabel(maxPeak.lead)} · ` : ""}{unit}</small>
        </div>
        <div>
          <dt>{focused ? "主要覆盖区" : "最新观测覆盖"}</dt>
          <dd>{focused ? focused.region ?? "—" : percent(observation.coverage)}</dd>
          <small>{focused ? "雷达网格" : `观测第 ${data.cutoff} 帧`}</small>
        </div>
      </dl>

      <div className="forecast-chart">
        <div className="forecast-chart-heading">
          <h3>逐帧阈值覆盖</h3>
          <span>{thresholdLabel}{interval ? " · 横轴为起报后分钟数" : ""}</span>
        </div>
        {maxCoverage ? (
          <div className="chart-layout">
            <div className="chart-axis" aria-hidden="true"><span>{axisMax}%</span><span>0%</span></div>
            <div className="chart-series" aria-label="各预报帧的阈值覆盖比例">
              {frames.map((frame) => (
                <button key={frame.lead} type="button" aria-pressed={frame.lead === selectedLead}
                  aria-label={`${leadLabel(frame.lead)}，阈值覆盖 ${percent(frame.coverage)}`}
                  title={`${leadLabel(frame.lead)} · ${percent(frame.coverage)}`}
                  onClick={() => selectLead(frame.lead)}>
                  <span className="chart-plot" aria-hidden="true">
                    <span className={`chart-bar ${frame.coverage === null ? "chart-bar-missing" : ""}`}
                      style={frame.coverage === null ? undefined : { height: `${frame.coverage * 10000 / axisMax}%` }} />
                  </span>
                  <span className="chart-lead">+{frame.lead * (interval ?? 1)}</span>
                </button>
              ))}
            </div>
          </div>
        ) : <p className="forecast-empty">当前预报缺少可用的逐帧覆盖数据。</p>}
        {selected && <div className="chart-readout" aria-live="polite">
          <strong>{leadLabel(selected.lead)}</strong>
          <span>目标第 {selected.target_frame} 帧</span>
          <span>覆盖 {percent(selected.coverage)}</span>
          <span>峰值 {peakText(selected.peak, unit)}{selected.peak === null ? "" : ` ${unit}`}</span>
          {selected.region && <span>{selected.region}</span>}
        </div>}
      </div>

      {data.comparison && <p className="forecast-comparison">{data.comparison}</p>}

      <details className="forecast-details">
        <summary><span>逐帧明细与触发规则</span><span className="chevron" aria-hidden="true" /></summary>
        {data.rule && <p>{data.rule}</p>}
        <div className="forecast-table-wrap" tabIndex={0} role="region" aria-label="逐帧明细表">
          <table className="forecast-table">
            <thead><tr><th scope="col">预报时效</th><th scope="col">目标帧</th><th scope="col">覆盖</th><th scope="col">峰值（{unit}）</th><th scope="col">主要覆盖区</th></tr></thead>
            <tbody>{frames.map((frame) => (
              <tr key={frame.lead} className={selectedLead === frame.lead ? "frame-selected" : ""}>
                <th scope="row">{leadLabel(frame.lead)}</th><td>{frame.target_frame}</td><td>{percent(frame.coverage)}</td>
                <td>{peakText(frame.peak, unit)}</td><td>{frame.region ?? "—"}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      </details>

      <p className="forecast-next"><strong>下一步</strong><span>{data.recommendation}</span></p>
      <footer className="forecast-foot"><span>{data.version}</span><span>{llm ? "大模型研判" : "规则摘要"}</span></footer>
    </section>
  );
}
