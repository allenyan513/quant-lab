/** 骨架：左边导航，右边页面。登录页不带导航。 */
import { NavLink, useLocation } from "react-router-dom";
import { post } from "./api/client";
import { useApi } from "./api/hooks";
import type { Me } from "./api/types";
import { ToastProvider } from "./components/Toast";
import { AppRoutes, NAV } from "./routes";

export default function App() {
  const loc = useLocation();
  const me = useApi<Me>(loc.pathname === "/login" ? null : "/me");
  if (loc.pathname === "/login") {
    return (
      <ToastProvider>
        <AppRoutes />
      </ToastProvider>
    );
  }
  const logout = async () => {
    await post("/logout");
    location.assign("/console/login");
  };
  return (
    <ToastProvider>
      <div className="shell">
        <nav className="nav" aria-label="导航">
          <div className="brand">
            quant<span>·</span>lab
          </div>
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === "/"} className={({ isActive }) => (isActive ? "active" : "")}>
              {n.label}
            </NavLink>
          ))}
          <div className="spacer" />
          {me.data?.auth && (
            <button className="link" onClick={logout}>
              退出登录
            </button>
          )}
        </nav>
        <main className="main">
          <AppRoutes />
        </main>
      </div>
    </ToastProvider>
  );
}
