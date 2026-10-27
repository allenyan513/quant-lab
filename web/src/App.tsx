import { NavLink, Route, Routes } from "react-router-dom";
import { Pill } from "@/design/ui";
import { BacktestPage, Backtests, Compare } from "@/pages/backtests";
import { CompanyPage, CompanySearch } from "@/pages/company";
import { DailyList, DailyPage } from "@/pages/daily";
import { FactorPage, Factors } from "@/pages/factors";
import { JobPage, NewBacktest } from "@/pages/launch";
import { PaperList, PaperPage } from "@/pages/paper";
import { DataQuality } from "@/pages/quality";
import { Overview } from "@/pages/overview";
import { Planned } from "@/pages/planned";
import { Strategies, StrategyPage } from "@/pages/strategies";
import { UniversePage } from "@/pages/universe";

/** Every page of docs/web-design.md section 6, in the order the sidebar shows
 *  them; `stage` marks the ones not built yet. */
export const PAGES = [
  { path: "/", label: "总览", stage: null, issue: 39 },
  { path: "/strategies", label: "策略", stage: null, issue: 40 },
  { path: "/backtests", label: "回测", stage: null, issue: 40 },
  { path: "/universe", label: "股票池", stage: null, issue: 41 },
  { path: "/companies", label: "公司", stage: null, issue: 41 },
  { path: "/factors", label: "因子研究", stage: null, issue: 43 },
  { path: "/data-quality", label: "数据质量", stage: null, issue: 44 },
  { path: "/paper", label: "模拟盘", stage: null, issue: 45 },
  { path: "/daily", label: "每日交易", stage: null, issue: null },
] as const;

export function App() {
  return (
    <div className="lab-frame">
      <nav className="lab-nav" aria-label="页面">
        <div className="lab-brand">
          quant-lab <span className="num c-muted2">qf</span>
        </div>
        {PAGES.map((p) => (
          <NavLink key={p.path} to={p.path} end={p.path === "/"} className="lab-nav-link">
            <span>{p.label}</span>
            {p.stage && <Pill size="sm">阶段 {p.stage}</Pill>}
          </NavLink>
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
          <Route path="/paper" element={<PaperList />} />
          <Route path="/paper/:name" element={<PaperPage />} />
          <Route path="/daily" element={<DailyList />} />
          <Route path="/daily/:name" element={<DailyPage />} />
          <Route path="/universe" element={<UniversePage />} />
          <Route path="/companies" element={<CompanySearch />} />
          <Route path="/companies/:sid" element={<CompanyPage />} />
          {PAGES.filter((p) => p.stage).map((p) => (
            <Route key={p.path} path={`${p.path}/*`} element={<Planned label={p.label} stage={p.stage!} issue={p.issue} />} />
          ))}
          <Route path="*" element={<Planned label="找不到这个页面" stage={null} issue={null} />} />
        </Routes>
      </main>
    </div>
  );
}
