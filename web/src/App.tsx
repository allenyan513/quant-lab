import { NavLink, Route, Routes } from "react-router-dom";
import { Pill } from "@/design/ui";
import { Overview } from "@/pages/overview";
import { Planned } from "@/pages/planned";

/** Every page of docs/web-design.md section 6, in the order the sidebar shows
 *  them; `stage` marks the ones not built yet. */
export const PAGES = [
  { path: "/", label: "总览", stage: null, issue: 39 },
  { path: "/strategies", label: "策略", stage: 2, issue: 40 },
  { path: "/backtests", label: "回测", stage: 2, issue: 40 },
  { path: "/universe", label: "股票池", stage: 2, issue: 41 },
  { path: "/companies", label: "公司", stage: 2, issue: 41 },
  { path: "/factors", label: "因子研究", stage: 3, issue: 43 },
  { path: "/data-quality", label: "数据质量", stage: 3, issue: 44 },
  { path: "/paper", label: "模拟盘", stage: 3, issue: 45 },
  { path: "/notes", label: "研究记录", stage: 3, issue: 46 },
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
          {PAGES.filter((p) => p.stage).map((p) => (
            <Route key={p.path} path={`${p.path}/*`} element={<Planned label={p.label} stage={p.stage!} issue={p.issue} />} />
          ))}
          <Route path="*" element={<Planned label="找不到这个页面" stage={null} issue={null} />} />
        </Routes>
      </main>
    </div>
  );
}
