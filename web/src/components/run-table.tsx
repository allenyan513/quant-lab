import { Link } from "react-router-dom";
import type { RunBrief } from "@/api";
import { Th, Td } from "@/design/ui";
import { fixed, pct, tone } from "@/lib/format";

/** Saved backtests, newest first; `picked` / `onPick` add the compare boxes. */
export function RunTable({ runs, picked, onPick, strategyColumn = true }: {
  runs: RunBrief[];
  picked?: string[];
  onPick?: (id: string) => void;
  strategyColumn?: boolean;
}) {
  return (
    <table>
      <thead>
        <tr>
          {onPick && <Th width={36}> </Th>}
          {strategyColumn && <Th>策略</Th>}
          <Th>回测</Th>
          <Th>区间</Th>
          <Th>股票池 / 成交</Th>
          <Th align="right">年化</Th>
          <Th align="right">夏普</Th>
          <Th align="right">超额 / 月</Th>
          <Th align="right">t</Th>
        </tr>
      </thead>
      <tbody>
        {runs.map((r) => (
          <tr key={r.id}>
            {onPick && (
              <Td>
                <input type="checkbox" aria-label={`对比 ${r.id}`} checked={picked?.includes(r.id) ?? false} onChange={() => onPick(r.id)} />
              </Td>
            )}
            {strategyColumn && (
              <Td>
                <Link className="c-accent" to={`/strategies/${r.strategy}`}>
                  {r.strategy}
                </Link>
              </Td>
            )}
            <Td num align="left">
              <Link className="c-accent" to={`/backtests/${r.id}`}>
                {r.created.replace("T", " ").slice(0, 16)}
              </Link>
            </Td>
            <Td num align="left">
              {r.start} → {r.end}
            </Td>
            <Td num align="left">
              {r.universe} / {r.fill}
            </Td>
            <Td num align="right" className={tone(r.return_year)}>
              {pct(r.return_year)}
            </Td>
            <Td num align="right">{fixed(r.sharpe)}</Td>
            <Td num align="right" className={tone(r.active_month)}>
              {pct(r.active_month, 2)}
            </Td>
            <Td num align="right">{fixed(r.active_t, 1, true)}</Td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
