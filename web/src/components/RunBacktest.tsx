/** "Run backtest" on a strategy's page: the dialog that queues a cloud backtest (POST /api/team/strategies/<name>/backtests, quantlab/runner/).
 * Start and end dates plus the strategy's parameters (get_parameter defaults and config.json); cash and benchmark are the ones in the code
 * (set_cash / set_benchmark; the engine's defaults are $100,000 and SPY), shown read-only. The code that runs is this server's (main).
 * On success it opens the new backtest's page. */
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { post } from "../api/client";
import { useApi } from "../api/hooks";
import type { Overview, StrategyCode } from "../api/types";
import { Chip } from "../design/ui";
import { codeLabel, dollars } from "../lib/format";
import { Button, ConfirmDialog, fieldStyle, InlineField } from "./console";

const MAX_YEARS = 20;

function yearsBefore(end: string, years: number): string {
  const d = new Date(`${end}T00:00:00Z`);
  d.setUTCFullYear(d.getUTCFullYear() - years);
  return d.toISOString().slice(0, 10);
}

/** autoOpen: open the dialog right away ("Run again" on a backtest page links to the strategy with ?run=1). */
export function RunBacktestButton({ name, title, code, autoOpen }: { name: string; title: string; code: StrategyCode; autoOpen?: boolean }) {
  const [open, setOpen] = useState(!!autoOpen);
  return (
    <>
      <Button kind="primary" onClick={() => setOpen(true)}>
        Run backtest
      </Button>
      {open && <RunBacktestDialog name={name} title={title} code={code} onClose={() => setOpen(false)} />}
    </>
  );
}

function RunBacktestDialog({ name, title, code, onClose }: { name: string; title: string; code: StrategyCode; onClose: () => void }) {
  const nav = useNavigate();
  const overview = useApi<Overview>("/overview");
  const today = code.today;
  const fromCode = code.start && code.start >= yearsBefore(today, MAX_YEARS) ? code.start : yearsBefore(today, 10);
  const [start, setStart] = useState(fromCode);
  const [end, setEnd] = useState(today);
  const [values, setValues] = useState<Record<string, string>>(code.parameters);
  const span = (years: number) => {
    setEnd(today);
    setStart(yearsBefore(today, years));
  };
  const tooLong = start < yearsBefore(end, MAX_YEARS);
  const ready = !!start && !!end && start <= end && end <= today && !tooLong;
  const run = async () => {
    const changed = Object.fromEntries(Object.entries(values).filter(([k, v]) => v !== code.parameters[k]));
    const r = await post<{ run_id: string }>(`/team/strategies/${encodeURIComponent(name)}/backtests`, { start, end, params: changed });
    nav(`/strategy/${encodeURIComponent(name)}/backtests/${r.run_id}`);
  };
  return (
    <ConfirmDialog title={`Run backtest · ${title}`} confirm="Run backtest" ready={ready} onConfirm={run} onClose={onClose}>
      <div className="cx-inline">
        <InlineField label="Start">
          <input type="date" value={start} max={end} onChange={(e) => setStart(e.target.value)} style={fieldStyle} />
        </InlineField>
        <InlineField label="End">
          <input type="date" value={end} max={today} onChange={(e) => setEnd(e.target.value)} style={fieldStyle} />
        </InlineField>
      </div>
      <div className="cx-inline">
        <Chip onClick={() => span(1)}>Last 1y</Chip>
        <Chip onClick={() => span(5)}>5y</Chip>
        <Chip onClick={() => span(10)}>10y</Chip>
        {code.start && <Chip onClick={() => { setStart(fromCode); setEnd(today); }}>From the code ({code.start.slice(0, 4)})</Chip>}
      </div>
      {tooLong && <span className="c-down">At most {MAX_YEARS} years per backtest.</span>}
      {Object.keys(values).length > 0 && (
        <div className="cx-stack-sm">
          <span className="ui-meta">Parameters (read by get_parameter)</span>
          <div className="cx-inline">
            {Object.entries(values).map(([k, v]) => (
              <InlineField key={k} label={k}>
                <input value={v} onChange={(e) => setValues({ ...values, [k]: e.target.value })} style={{ ...fieldStyle, width: 140 }} />
              </InlineField>
            ))}
          </div>
        </div>
      )}
      <dl className="cx-kv" style={{ gridTemplateColumns: "110px minmax(0, 1fr)", gap: "6px 12px", padding: 12, background: "var(--panel-2)", borderRadius: "var(--radius-sm)" }}>
        <dt>Cash</dt>
        <dd className="num">
          {dollars(code.cash)} <span className="ui-meta">({code.cash_set ? "set in the code" : "engine default"})</span>
        </dd>
        <dt>Benchmark</dt>
        <dd className="num">{code.benchmark}</dd>
        <dt>Code</dt>
        <dd className="num">{codeLabel(code.version)}</dd>
        <dt>Data</dt>
        <dd className="num">
          {overview.data?.data.version ?? "—"} <span className="ui-meta">(read-only)</span>
        </dd>
      </dl>
      <p className="ui-meta" style={{ margin: 0 }}>
        Runs in the cloud, about 2–6 minutes for 15 years. One run per person at a time; at most {MAX_YEARS} years.
      </p>
    </ConfirmDialog>
  );
}
