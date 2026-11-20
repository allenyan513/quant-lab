/** 后台专用、基于 Terminal：后台的外框。
 *
 * 顶栏照 Terminal 的 PublicPage（quant-trading 的 components/public-chrome.tsx）：56px 的白色 .app-bar，只放字标和
 * 右边的少量信息（数据版本、退出登录）。下面没有页脚——后台是一个人的工作台，不是网站地图上的一页。
 *
 * 导航在左边（Allen 2026-11-20："我喜欢导航栏放在左边的布局"），照搬 sweetvaluelab 运维后台（/account/admin）的
 * 外框：quant-trading c1f7bab4 的 pages/account/admin/console.tsx 第 228–250 行——
 *   <div class="ops"> … <div class="shell"> <nav class="side"> 按组列出（每组一个 group-label 加若干链接，
 *   当前页 aria-current="page"） <div class="pane">
 * 样式在 src/design/side-nav.css（原样搬的 admin.css 那几条）。手机宽时侧栏变成一行可横向滚动的分组。
 * 子页面（评级的"两个模型对比 / 一只股票"、数据的各个分页）仍是页内的 TabStrip，不进侧栏。
 */
import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Overview } from "../api/types";
import { PageSection } from "../design/public-chrome";
import { productState } from "../lib/grades";
import { StatusDot } from "./console";
import "../design/side-nav.css";

/** 侧栏的三组（照运维后台"按组列出"的做法）。 */
export const GROUPS: readonly { label: string; items: readonly { to: string; label: string }[] }[] = [
  {
    label: "日常",
    items: [
      { to: "/", label: "总览" },
      { to: "/grades", label: "评级" },
      { to: "/runs", label: "任务" },
    ],
  },
  {
    label: "模型和研究",
    items: [
      { to: "/models", label: "模型" },
      { to: "/research", label: "研究" },
      { to: "/backtests", label: "回测" },
      { to: "/strategies", label: "策略" },
    ],
  },
  {
    label: "数据",
    items: [{ to: "/data", label: "数据" }],
  },
];

const ALL = GROUPS.flatMap((g) => g.items);

/** 一个路径属于侧栏的哪一项：最长的前缀（/tickers 算评级）。 */
export function sectionOf(pathname: string): string {
  if (pathname.startsWith("/tickers")) return "/grades";
  return ALL.filter((n) => n.to !== "/" && (pathname === n.to || pathname.startsWith(`${n.to}/`)))[0]?.to ?? "/";
}

/** 今天主模型的状态 → 顶栏状态点的颜色：已发布 = 绿，失败或冲突 = 橙红，其余（等待、还没开始）= 琥珀。 */
function dotTone(o: Overview | undefined): "up" | "warn" | "down" | "muted" {
  const p = o?.products.find((x) => x.product === "grades");
  if (!p) return "muted";
  const t = productState(p.state).tone;
  return t === "up" ? "up" : t === "down" ? "down" : "warn";
}

/** 56px 的顶栏：字标，右边是状态点加当前数据版本（点进总览）、退出登录。 */
export function AppBar({ onSignOut, overview }: { onSignOut?: () => void; overview?: Overview }) {
  const p = overview?.products.find((x) => x.product === "grades");
  return (
    <header className="app-bar">
      <PageSection as="div" pad="flush" className="app-bar-in">
        <Link to="/" className="app-word">
          quant-lab
        </Link>
        <div className="app-spacer" />
        {overview && (
          <Link to="/" className="cx-status" title={p ? `${p.as_of} 主模型 ${p.primary ?? "—"}：${productState(p.state).text}` : undefined}>
            <StatusDot tone={dotTone(overview)} />
            <span className="num ui-meta hide-mobile">数据 {overview.data.version ?? "—"}</span>
          </Link>
        )}
        {onSignOut && (
          <button type="button" className="nav-link cx-link" onClick={onSignOut}>
            退出登录
          </button>
        )}
      </PageSection>
    </header>
  );
}

export function SideNav() {
  const active = sectionOf(useLocation().pathname);
  return (
    <nav className="side" aria-label="后台的各部分">
      {GROUPS.map((g) => (
        <div key={g.label} className="group">
          <span className="group-label">{g.label}</span>
          {g.items.map((i) => (
            <Link key={i.to} to={i.to} aria-current={i.to === active ? "page" : undefined}>
              {i.label}
            </Link>
          ))}
        </div>
      ))}
    </nav>
  );
}

/** 顶栏 + 左侧导航 + 页面。没有页脚。 */
export function ConsolePage({ children, onSignOut }: { children: ReactNode; onSignOut?: () => void }) {
  const o = useApi<Overview>("/overview", { refresh: 60 });
  return (
    <>
      <AppBar onSignOut={onSignOut} overview={o.data} />
      <main className="app-main">
        <PageSection pad="page" className="ops">
          <div className="shell">
            <SideNav />
            <div className="pane">{children}</div>
          </div>
        </PageSection>
      </main>
    </>
  );
}
