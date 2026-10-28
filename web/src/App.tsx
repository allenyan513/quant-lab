import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { Pill } from "@/design/ui";
import { BacktestPage, Backtests, Compare } from "@/pages/backtests";
import { CompanyPage, CompanySearch } from "@/pages/company";
import { FactorPage, Factors } from "@/pages/factors";
import { IbkrLive } from "@/pages/ibkr-live";
import { IbkrList, IbkrPage } from "@/pages/ibkr-paper";
import { JobPage, NewBacktest } from "@/pages/launch";
import { DataQuality } from "@/pages/quality";
import { Overview } from "@/pages/overview";
import { Planned } from "@/pages/planned";
import { ShadowList, ShadowPage } from "@/pages/shadow";
import { Strategies, StrategyPage } from "@/pages/strategies";
import { UniversePage } from "@/pages/universe";

/** The sidebar (docs/web-design.md section 6), grouped by what a visit is
 *  for and ordered by how often: trading every day, research when there is
 *  an idea, data once a month. 交易 runs from the least real to the most:
 *  booked here, an IBKR paper account, real money - the ladder a strategy
 *  climbs. `soon` marks a page that is not open yet. */
export const NAV: { group: string | null; pages: { path: string; label: string; soon?: string }[] }[] = [
  { group: null, pages: [{ path: "/", label: "总览" }] },
  {
    group: "交易",
    pages: [
      { path: "/shadow", label: "影子账本" },
      { path: "/ibkr-paper", label: "IBKR 模拟盘" },
      { path: "/ibkr-live", label: "IBKR 实盘", soon: "未开通" },
    ],
  },
  {
    group: "研究",
    pages: [
      { path: "/factors", label: "因子研究" },
      { path: "/strategies", label: "策略" },
      { path: "/backtests", label: "回测" },
    ],
  },
  {
    group: "数据",
    pages: [
      { path: "/universe", label: "股票池" },
      { path: "/companies", label: "公司" },
      { path: "/data-quality", label: "数据质量" },
    ],
  },
];

/** An old address (/paper, /daily before 10/27): the same page under its new path. */
function Moved({ from, to }: { from: string; to: string }) {
  const { pathname, search } = useLocation();
  return <Navigate replace to={to + pathname.slice(from.length) + search} />;
}

export function App() {
  return (
    <div className="lab-frame">
      <nav className="lab-nav" aria-label="页面">
        <div className="lab-brand">
          quant-lab <span className="num c-muted2">qf</span>
        </div>
        {NAV.map((g) => (
          <div key={g.group ?? "top"} className="lab-nav-group" role="group" aria-label={g.group ?? undefined}>
            {g.group && <div className="lab-nav-heading">{g.group}</div>}
            {g.pages.map((p) => (
              <NavLink key={p.path} to={p.path} end={p.path === "/"} className="lab-nav-link" data-soon={p.soon ? "" : undefined}>
                <span>{p.label}</span>
                {p.soon && <Pill size="sm">{p.soon}</Pill>}
              </NavLink>
            ))}
          </div>
        ))}
      </nav>
      <main className="lab-main">
        <Routes>
          <Route path="/" element={<Overview />} />
          <Route path="/strategies" element={<Strategies />} />
          <Route path="/strategies/:name" element={<StrategyPage />} />
          <Route path="/backtests" element={<Backtests />} />
          <Route path="/backtests/compare" element={<Compare />} />
          <Route path="/backtests/new" element={<NewBacktest />} />
          <Route path="/jobs/:id" element={<JobPage />} />
          <Route path="/backtests/:id" element={<BacktestPage />} />
          <Route path="/factors" element={<Factors />} />
          <Route path="/factors/:name" element={<FactorPage />} />
          <Route path="/data-quality" element={<DataQuality />} />
          <Route path="/shadow" element={<ShadowList />} />
          <Route path="/shadow/:name" element={<ShadowPage />} />
          <Route path="/ibkr-paper" element={<IbkrList />} />
          <Route path="/ibkr-paper/:name" element={<IbkrPage />} />
          <Route path="/ibkr-live/*" element={<IbkrLive />} />
          <Route path="/paper/*" element={<Moved from="/paper" to="/shadow" />} />
          <Route path="/daily/*" element={<Moved from="/daily" to="/ibkr-paper" />} />
          <Route path="/universe" element={<UniversePage />} />
          <Route path="/companies" element={<CompanySearch />} />
          <Route path="/companies/:sid" element={<CompanyPage />} />
          <Route path="*" element={<Planned label="找不到这个页面" stage={null} issue={null} />} />
        </Routes>
      </main>
    </div>
  );
}
