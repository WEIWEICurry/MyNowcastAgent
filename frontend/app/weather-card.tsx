type WeatherPoint = {
  at: string;
  mm: number;
  kind?: string;
  condition?: string;
  temperature?: number;
  wind?: number;
  probability?: number | null;
};

type WeatherWindow = {
  start: string;
  end: string;
  expected: number;
  available: number;
  wet: number;
  max_mm: number | null;
  complete: boolean;
  preferred?: boolean;
};

export type WeatherResult = {
  kind: "hourly" | "rain" | "compare";
  headline: string;
  location: string;
  timezone: string;
  updated_at: string | null;
  queried_at: string;
  source_url: string;
  attributions: string[];
  points: WeatherPoint[];
  windows: WeatherWindow[];
};

export default function WeatherCard({ data }: { data: WeatherResult }) {
  const hourly = data.kind === "hourly";
  const title = data.kind === "compare" ? "出发时段比较" : hourly ? "逐小时天气" : "分钟级降水";
  const formatter = new Intl.DateTimeFormat("zh-CN", {
    timeZone: data.timezone, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  });
  const time = (value: string) => {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "时间未提供" : formatter.format(date);
  };

  return (
    <section className="forecast forecast-report" aria-label={title}>
      <header className="forecast-head"><h2>{title}</h2><span className="mode"><i /> 真实天气</span></header>
      <p className="forecast-meta">{data.location} · 查询地点代表点</p>
      <p className="forecast-summary">{data.headline}</p>
      {data.windows.length > 0 && (
        <div className="weather-windows">
          {data.windows.map((window) => (
            <section key={window.start} className={window.preferred ? "weather-window weather-window-preferred" : "weather-window"}>
              <h3>{time(window.start)} 至 {time(window.end)} {window.preferred && <span>优先时段</span>}</h3>
              <p>{window.complete ? "预报时点齐全" : "预报资料不齐"} · {window.available}/{window.expected} 个时点</p>
              <p>有降水的时点 {window.wet} 个 · 最大 5 分钟降水量 {window.max_mm === null ? "缺失" : `${window.max_mm} mm`}</p>
            </section>
          ))}
        </div>
      )}
      {data.points.length > 0 && (
        <details className="forecast-details">
          <summary><span>{hourly ? "逐小时明细" : "逐时点降水明细"}</span><span className="chevron" aria-hidden="true" /></summary>
          <div className="forecast-table-wrap" tabIndex={0} role="region" aria-label="天气预报明细">
            <table className="forecast-table">
              <thead><tr><th scope="col">当地时间</th>{hourly ? <><th scope="col">天气</th><th scope="col">气温</th><th scope="col">风速</th><th scope="col">降水</th><th scope="col">降水概率</th></> :
                <><th scope="col">5 分钟降水量</th><th scope="col">类型</th></>}</tr></thead>
              <tbody>{data.points.map((point) => <tr key={point.at}>
                <th scope="row">{time(point.at)}</th>
                {hourly ? <><td>{point.condition}</td><td>{point.temperature} °C</td><td>{point.wind} m/s</td><td>{point.mm} mm</td>
                  <td>{point.probability == null ? "—" : `${Math.round(point.probability * 100)}%`}</td></> :
                  <><td>{point.mm} mm</td><td>{point.mm === 0 ? "—" : point.kind === "rain" ? "雨" : point.kind === "snow" ? "雪" : "降水"}</td></>}
              </tr>)}</tbody>
            </table>
          </div>
        </details>
      )}
      <p className="forecast-next">{data.kind === "compare" ? "按地点预报比较时段。沿途情况需结合路线位置核查。" : "预报按查询地点的当地时间显示。"}</p>
      <footer className="forecast-foot">
        <a href={data.source_url} target="_blank" rel="noreferrer">和风天气</a>
        <span>{data.updated_at ? `预报更新 ${time(data.updated_at)}` : `查询时间 ${time(data.queried_at)}`}</span>
        {data.attributions.map((source, index) => <span key={index}>{source}</span>)}
      </footer>
    </section>
  );
}
