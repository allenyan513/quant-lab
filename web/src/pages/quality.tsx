import { type FormEvent, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, type Review, type Reviews, type Suspect, type Verdict } from "@/api";
import { Code, PageHead, Waiting } from "@/components/page";
import { Empty, KpiCell, KpiStrip, Panel, PanelFoot, PanelHead, Pill, Segmented, Td, Th } from "@/design/ui";
import { cap, fixed, pct, tone } from "@/lib/format";
import { useReloadable } from "@/lib/use-api";

const WHY: Record<Suspect["why"], string> = { shares: "股数", jump: "跳变", "shares+jump": "股数 + 跳变" };
const range = (r: { first: string; last: string | null }) => `${r.first} → ${r.last ?? "现在"}`;

/** 数据质量: the hand-checked market caps and the flags that have no verdict yet;
 *  a verdict written here is caps.add's line in qf/data/cap_reviews.csv. */
export function DataQuality() {
  const [params, setParams] = useSearchParams();
  const month = params.get("month") ?? undefined;
  const sus = useReloadable(() => api.capSuspects(month), [month]);
  const rev = useReloadable(api.capReviews);
  const [written, setWritten] = useState<string>();
  if (!sus.data || !rev.data) return <Waiting title="数据质量" error={sus.error ?? rev.error} />;
  const s = sus.data;
  const r = rev.data;
  const open = Object.values(s.counts).reduce((a, b) => a + b, 0);
  const onWritten = (line: string) => {
    setWritten(line);
    sus.reload();
    rev.reload();
  };
  return (
    <>
      <PageHead
        title="数据质量"
        sub="P6 / FMP 的市值有时是错的：用了后来的股数、拆股调整后的价格、优先股的价格，让小公司看起来超过 100 亿。没有规则能把它们和真的大公司干净地分开，所以人工判定：wrong 的区间从股票池里拿掉，real 的区间不再提示。"
      />
      <Panel flush>
        <KpiStrip columns={4}>
          <KpiCell label="判定为 wrong" value={r.reviews.filter((x) => x.verdict === "wrong").length} sub="这些月份不进股票池" />
          <KpiCell label="判定为 real" value={r.reviews.filter((x) => x.verdict === "real").length} sub="看过，市值是对的" />
          <KpiCell label={`${s.month} 待看`} value={s.suspects.length} tone={s.suspects.length ? "down" : undefined} />
          <KpiCell label="所有月份待看" value={open} sub={`${Object.keys(s.counts).length} 个月有`} />
        </KpiStrip>
      </Panel>

      {written && (
        <Panel flush>
          <PanelHead title="已写进 qf/data/cap_reviews.csv" note="检查 git diff 以后提交；股票池、回测从现在起用新的判定" />
          <Code>{written}</Code>
        </Panel>
      )}

      <Panel flush>
        <PanelHead title="待看的市值" note="100 亿以上、eligible、两项检查之一报了、还没有判定的公司">
          <select className="lab-select num" value={s.month} onChange={(e) => setParams({ month: e.target.value }, { replace: true })} aria-label="月份">
            {[...s.months].reverse().map((m) => (
              <option key={m} value={m}>
                {m}
                {s.counts[m] ? ` · ${s.counts[m]}` : ""}
              </option>
            ))}
          </select>
        </PanelHead>
        <div className="lab-chips">
          <span className="ui-meta">还有待看的月份：</span>
          {Object.entries(s.counts)
            .reverse()
            .map(([m, n]) => (
              <button key={m} type="button" className="chip num" aria-pressed={m === s.month} onClick={() => setParams({ month: m }, { replace: true })}>
                {m} <span className="c-muted">{n}</span>
              </button>
            ))}
        </div>
        {s.suspects.length ? (
          <SuspectTable s={s.suspects} month={s.month} verdicts={s.verdicts} reasons={r.reasons} onWritten={onWritten} />
        ) : (
          <Empty>{s.month} 没有要看的</Empty>
        )}
        <PanelFoot>
          <span className="ui-meta">
            股数：市值 &gt; {r.checks.shares_x}× 报表股数 × 股价，且每天成交不到市值的 {pct(r.checks.turnover, 0, false)}。跳变：市值比上个月涨了 {r.checks.jump_x}× 以上、超出当月收益能解释的（换股合并、刚上市的第一个月也会报）。和{" "}
            <span className="num">python -m qf data check-caps --month {s.month}</span> 是同一份名单。
          </span>
        </PanelFoot>
      </Panel>

      <ReviewTable r={r} />
    </>
  );
}

function SuspectTable({ s, month, verdicts, reasons, onWritten }: { s: Suspect[]; month: string; verdicts: Review[]; reasons: string[]; onWritten: (line: string) => void }) {
  const [open, setOpen] = useState<{ sid: string; verdict: Verdict }>();
  const hot = (on: boolean) => (on ? "c-down" : undefined);
  return (
    <table>
      <thead>
        <tr>
          <Th>代码</Th>
          <Th>公司</Th>
          <Th align="right">市值</Th>
          <Th align="right">上个月</Th>
          <Th align="right">当月收益</Th>
          <Th align="right">股数倍数</Th>
          <Th align="right">换手 / 天</Th>
          <Th align="right">跳变倍数</Th>
          <Th>检查</Th>
          <Th>判定</Th>
        </tr>
      </thead>
      <tbody>
        {s.map((x) => {
          const had = verdicts.filter((v) => v.sid === x.sid);
          return [
            <tr key={x.sid}>
              <Td num align="left">
                <Link className="c-accent" to={`/companies/${x.sid}`}>
                  {x.ticker}
                </Link>
              </Td>
              <Td>
                {x.name}
                <div className="ui-meta">
                  {x.sector}
                  {had.map((v) => (
                    <span key={v.first}>
                      {" "}
                      · 已有 {v.verdict} {range(v)}
                    </span>
                  ))}
                </div>
              </Td>
              <Td num>{cap(x.mcap)}</Td>
              <Td num>{x.prev_mcap == null ? "—" : cap(x.prev_mcap)}</Td>
              <Td num className={tone(x.ret)}>{pct(x.ret)}</Td>
              <Td num className={hot(x.why.includes("shares"))}>{fixed(x.shares_x, 1)}×</Td>
              <Td num className={hot(x.why.includes("shares"))}>{pct(x.turnover, 2, false)}</Td>
              <Td num className={hot(x.why.includes("jump"))}>{fixed(x.jump_x, 2)}×</Td>
              <Td>
                <Pill tone="warn">{WHY[x.why]}</Pill>
              </Td>
              <Td>
                <div className="lab-head-x">
                  {(["wrong", "real"] as const).map((v) => (
                    <button key={v} type="button" className="chip" aria-pressed={open?.sid === x.sid && open.verdict === v} onClick={() => setOpen(open?.sid === x.sid && open.verdict === v ? undefined : { sid: x.sid, verdict: v })}>
                      {v}
                    </button>
                  ))}
                </div>
              </Td>
            </tr>,
            open?.sid === x.sid && (
              <tr key={`${x.sid}-form`}>
                <Td colSpan={10} className="lab-inset">
                  <VerdictForm
                    key={open.verdict}
                    s={x}
                    month={month}
                    verdict={open.verdict}
                    reasons={reasons}
                    onWritten={(line) => {
                      setOpen(undefined);
                      onWritten(line);
                    }}
                  />
                </Td>
              </tr>
            ),
          ];
        })}
      </tbody>
    </table>
  );
}

function VerdictForm({ s, month, verdict, reasons, onWritten }: { s: Suspect; month: string; verdict: Verdict; reasons: string[]; onWritten: (line: string) => void }) {
  const [first, setFirst] = useState(month);
  const [last, setLast] = useState<string | null>(month);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string>();
  const [sending, setSending] = useState(false);
  const picks = reasons.filter((x) => (verdict === "real") === x.startsWith("real"));
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSending(true);
    setError(undefined);
    api.addReview({ sid: s.sid, first, last, verdict, reason }).then(
      (r) => onWritten(r.line),
      (err: Error) => {
        setError(err.message);
        setSending(false);
      },
    );
  };
  return (
    <form onSubmit={submit} className="lab-form lab-form-inline">
      <span>
        {s.ticker} 判为 <Pill tone={verdict === "wrong" ? "down" : "muted"}>{verdict}</Pill>
      </span>
      <p className="ui-meta">{verdict === "wrong" ? "这些月份的 eligible 会变成 False：不进股票池、回测和研究" : "看过，市值是对的：区间里股数检查不再报；闭区间里跳变检查也不再报，开区间只在第一个月"}</p>

      <label htmlFor={`vf-first-${s.sid}`}>区间</label>
      <div className="lab-form-row">
        <input id={`vf-first-${s.sid}`} type="month" className="lab-input num" required value={first} onChange={(e) => setFirst(e.target.value)} />
        <span className="c-muted">→</span>
        <input type="month" aria-label="到" className="lab-input num" disabled={last === null} value={last ?? ""} onChange={(e) => setLast(e.target.value)} required={last !== null} />
        <label className="ui-meta">
          <input type="checkbox" checked={last === null} onChange={(e) => setLast(e.target.checked ? null : month)} /> 到现在（开区间）
        </label>
      </div>

      <label htmlFor={`vf-reason-${s.sid}`}>理由</label>
      <div>
        <input id={`vf-reason-${s.sid}`} className="lab-input lab-wide" list={`vf-reasons-${s.sid}`} required value={reason} onChange={(e) => setReason(e.target.value)} placeholder="看到了什么：股价只有拆股调整后才说得通、报表股数 × 股价、成交量……" />
        <datalist id={`vf-reasons-${s.sid}`}>
          {picks.map((x) => (
            <option key={x} value={x} />
          ))}
        </datalist>
        <p className="ui-meta">下拉里是以前用过的理由</p>
      </div>

      <span />
      <div className="lab-form-row">
        <button type="submit" className="lab-button" disabled={sending}>
          {sending ? "写入中…" : "写进 cap_reviews.csv"}
        </button>
        {error && <span className="c-down">{error}</span>}
      </div>
    </form>
  );
}

function ReviewTable({ r }: { r: Reviews }) {
  const [only, setOnly] = useState<"all" | Verdict>("all");
  const [text, setText] = useState("");
  const t = text.trim().toUpperCase();
  const shown = r.reviews.filter((x) => (only === "all" || x.verdict === only) && (!t || x.ticker.includes(t) || (x.name ?? "").toUpperCase().includes(t) || x.reason.toUpperCase().includes(t)));
  return (
    <Panel flush>
      <PanelHead title="判定表" note="qf/data/cap_reviews.csv">
        <Segmented
          options={[
            { key: "all", label: "全部" },
            { key: "wrong", label: "wrong" },
            { key: "real", label: "real" },
          ]}
          value={only}
          onChange={setOnly}
        />
        <input className="lab-input" placeholder="代码 / 名字 / 理由" value={text} onChange={(e) => setText(e.target.value)} />
      </PanelHead>
      <table>
        <thead>
          <tr>
            <Th>代码</Th>
            <Th>公司</Th>
            <Th>区间</Th>
            <Th>判定</Th>
            <Th>理由</Th>
          </tr>
        </thead>
        <tbody>
          {shown.map((x) => (
            <tr key={`${x.sid}-${x.first}`}>
              <Td num align="left">
                <Link className="c-accent" to={`/companies/${x.sid}`}>
                  {x.ticker}
                </Link>
              </Td>
              <Td>{x.name}</Td>
              <Td num align="left" className="lab-nowrap">
                {range(x)}
              </Td>
              <Td>
                <Pill tone={x.verdict === "wrong" ? "down" : "muted"}>{x.verdict}</Pill>
              </Td>
              <Td className="c-muted">{x.reason}</Td>
            </tr>
          ))}
        </tbody>
      </table>
      <PanelFoot>
        <span className="ui-meta">
          显示 <span className="num">{shown.length}</span> / <span className="num">{r.reviews.length}</span>
        </span>
      </PanelFoot>
    </Panel>
  );
}
