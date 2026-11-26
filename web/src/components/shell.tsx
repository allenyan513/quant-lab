/** 后台专用、基于 Terminal：后台的外框。
 *
 * 顶栏照 Terminal 的 PublicPage（quant-trading 的 components/public-chrome.tsx）：56px 的白色 .app-bar，只放字标和
 * 右边的少量信息（数据版本、退出）。下面没有页脚——后台是一个人的工作台，不是网站地图上的一页。
 *
 * 导航在左边（Allen 2026-11-20："我喜欢导航栏放在左边的布局"），照搬 sweetvaluelab 运维后台（/account/admin）的
 * 外框：quant-trading c1f7bab4 的 pages/account/admin/console.tsx 第 228–250 行——
 *   <div class="ops"> … <div class="shell"> <nav class="side"> 按组列出（每组一个 group-label 加若干链接，
 *   当前页 aria-current="page"） <div class="pane">
 * 样式在 src/design/side-nav.css（原样搬的 admin.css 那几条）。手机宽时侧栏变成一行可横向滚动的分组。
 * 子页面（评级的"两个版本对比 / 一只股票"、数据的各个分页）仍是页内的 TabStrip，不进侧栏。
 * 一个策略里面的各部分也是分页（components/StrategyLayout.tsx）。
 */
import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { LabMe, Overview, ProductInfo, TeamStrategies } from "../api/types";
import { PageSection } from "../design/public-chrome";
import { Pill } from "../design/ui";
import { productState } from "../lib/grades";
import { strategyPath, useProducts } from "../lib/product";
import { StatusDot } from "./console";
import "../design/side-nav.css";

type Group = { label: string; items: { to: string; label: string }[] };

/** 侧栏的三组（Allen 2026-11-22）：总览；策略；所有策略共用的数据、因子库和每日运行。
 *  策略一组先是评级产品（长期、短期，名单来自后端的 products 登记表），再是所有人用 ql new 登记的策略
 *  （2026-11-26，名单在库里，按登记时间排）。加策略都不用改这里。产品里面的评级、版本、研究、回测、运行是产品页顶上的分页。 */
export function groups(products: ProductInfo[], team: TeamStrategies["strategies"] = []): Group[] {
  return [
    { label: "Today", items: [{ to: "/", label: "Overview" }] },
    {
      label: "Strategies",
      items: [
        ...products.map((p) => ({ to: strategyPath(p.key), label: p.title })),
        ...team.map((t) => ({ to: `/strategy/${t.name}`, label: t.title })),
      ],
    },
    {
      label: "Shared",
      items: [
        { to: "/data", label: "Data" },
        { to: "/factors", label: "Factors" },
        { to: "/daily", label: "Daily runs" },
      ],
    },
  ];
}

/** 一个路径属于侧栏的哪一项：最长的前缀。 */
export function sectionOf(pathname: string, all: Group[]): string {
  const items = all.flatMap((g) => g.items).filter((n) => n.to !== "/" && (pathname === n.to || pathname.startsWith(`${n.to}/`)));
  return items.sort((a, b) => b.to.length - a.to.length)[0]?.to ?? "/";
}

/** 今天当前版本的状态 → 顶栏状态点的颜色：已发布 = 绿，失败或冲突 = 橙红，其余（等待、还没开始）= 琥珀。 */
function dotTone(o: Overview | undefined): "up" | "warn" | "down" | "muted" {
  // 所有有当前版本的策略里最差的那个：一个坏了就是红
  const tones = (o?.products ?? []).filter((x) => x.primary).map((x) => productState(x.state).tone);
  if (!tones.length) return "muted";
  if (tones.includes("down")) return "down";
  return tones.every((t) => t === "up") ? "up" : "warn";
}

/** 56px 的顶栏：字标，右边是状态点加当前数据版本（点进总览）、谁登录的、退出。 */
export function AppBar({ onSignOut, overview, me }: { onSignOut?: () => void; overview?: Overview; me?: LabMe }) {
  const ps = (overview?.products ?? []).filter((x) => x.primary);
  return (
    <header className="app-bar">
      <PageSection as="div" pad="flush" className="app-bar-in">
        <Link to="/" className="app-word">
          quant-lab
        </Link>
        <div className="app-spacer" />
        {overview && (
          <Link to="/" className="cx-status" title={ps.map((p) => `${p.product} ${p.as_of} current version ${p.primary}: ${productState(p.state).text}`).join("\n") || undefined}>
            <StatusDot tone={dotTone(overview)} />
            <span className="num ui-meta hide-mobile">Data {overview.data.version ?? "—"}</span>
          </Link>
        )}
        {me && me.kind !== "local" && <Who me={me} />}
        {onSignOut && (
          <button type="button" className="nav-link cx-link" onClick={onSignOut}>
            Sign out
          </button>
        )}
      </PageSection>
    </header>
  );
}

/** 谁登录的：登录的人显示邮箱（admin 加一个标记）；主令牌显示"主令牌"。 */
function Who({ me }: { me: LabMe }) {
  const text = me.kind === "machine" ? "Master token" : (me.email ?? me.name ?? me.user_id ?? "");
  return (
    <span className="cx-inline hide-mobile" title={me.kind === "member" ? (me.role === "admin" ? "Admin: can change data" : "Member: read-only") : "Signed in with the master token"}>
      <span className="num ui-meta">{text}</span>
      {me.role === "admin" && <Pill tone="accent">Admin</Pill>}
    </span>
  );
}

export function SideNav() {
  const team = useApi<TeamStrategies>("/team/strategies", { refresh: 300 }).data?.strategies;
  const all = groups(useProducts().data?.products ?? [], team);
  const active = sectionOf(useLocation().pathname, all);
  return (
    <nav className="side" aria-label="Console sections">
      {all.map((g) => (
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
export function ConsolePage({ children, onSignOut, me }: { children: ReactNode; onSignOut?: () => void; me?: LabMe }) {
  const o = useApi<Overview>("/overview", { refresh: 60 });
  return (
    <>
      <AppBar onSignOut={onSignOut} overview={o.data} me={me} />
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
