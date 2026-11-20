/** 后台专用、基于 Terminal：后台的外框。
 *
 * 照 Terminal 的 PublicPage（quant-trading 的 components/public-chrome.tsx）和它对"账户控制台"的处理来：
 * 56px 的顶栏（.app-bar：字标、主导航、右边是退出登录），下面是页面（.app-main），**没有页脚**——后台是一个人的
 * 工作台，不是网站地图上的一页。网站顶栏里的大菜单、站内搜索、写作入口、登录后台都用不上，所以没有搬 AppBar 本身，
 * 只用了它的 class：.app-bar / .app-bar-in / .app-word / .app-nav-desktop / .nav-link，手机上是 .app-menu 的那一套
 * （导航收进一个按钮，往下展开）。样式全在 src/design/terminal.css。
 */
import { useEffect, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { PageSection } from "../design/public-chrome";

export const NAV = [
  { to: "/", label: "总览" },
  { to: "/grades", label: "评级" },
  { to: "/models", label: "模型" },
  { to: "/runs", label: "任务" },
  { to: "/backtests", label: "回测" },
  { to: "/strategies", label: "策略" },
  { to: "/data", label: "数据" },
  { to: "/research", label: "研究" },
];

/** 一个路径属于哪一节：最长的前缀（/tickers 算评级）。 */
export function sectionOf(pathname: string): string {
  if (pathname.startsWith("/tickers")) return "/grades";
  return NAV.filter((n) => n.to !== "/" && (pathname === n.to || pathname.startsWith(`${n.to}/`)))[0]?.to ?? "/";
}

export function AppBar({ onSignOut }: { onSignOut?: () => void }) {
  const { pathname } = useLocation();
  const active = sectionOf(pathname);
  return (
    <header className="app-bar">
      <PageSection as="div" pad="flush" className="app-bar-in">
        <Link to="/" className="app-word">
          quant-lab
        </Link>
        <nav aria-label="主导航" className="app-nav-desktop">
          {NAV.map((n) => (
            <Link key={n.to} to={n.to} aria-current={n.to === active ? "page" : undefined} className="nav-link">
              {n.label}
            </Link>
          ))}
        </nav>
        <div className="app-spacer" />
        {onSignOut && (
          <button type="button" className="nav-link hide-mobile cx-link" onClick={onSignOut}>
            退出登录
          </button>
        )}
        <PhoneMenu active={active} onSignOut={onSignOut} />
      </PageSection>
    </header>
  );
}

/** 手机上（≤767px）：主导航收进右边的按钮，往下展开（Terminal 的 .app-menu）。换页就收起。 */
function PhoneMenu({ active, onSignOut }: { active: string; onSignOut?: () => void }) {
  const [open, setOpen] = useState(false);
  const { pathname } = useLocation();
  useEffect(() => setOpen(false), [pathname]);
  return (
    <div className="app-menu">
      <button type="button" className="app-menu-btn" aria-expanded={open} aria-label="菜单" onClick={() => setOpen((o) => !o)}>
        <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden>
          {open ? (
            <path d="M5 5l10 10M15 5L5 15" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
          ) : (
            <path d="M3 6h14M3 10h14M3 14h14" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
          )}
        </svg>
      </button>
      {open && (
        <nav className="app-menu-pop" aria-label="主导航">
          {NAV.map((n) => (
            <Link key={n.to} to={n.to} aria-current={n.to === active ? "page" : undefined} className="app-menu-item nav-link">
              {n.label}
            </Link>
          ))}
          {onSignOut && (
            <button type="button" className="app-menu-item cx-link" onClick={onSignOut}>
              退出登录
            </button>
          )}
        </nav>
      )}
    </div>
  );
}

/** 顶栏 + 页面。没有页脚。 */
export function ConsolePage({ children, onSignOut }: { children: ReactNode; onSignOut?: () => void }) {
  return (
    <>
      <AppBar onSignOut={onSignOut} />
      <main className="app-main">{children}</main>
    </>
  );
}
