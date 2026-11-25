/** 外框（顶栏 + 页面，没有页脚）和路由。登录页只有顶栏的字标。 */
import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { LOGIN, setToken } from "./api/client";
import { useApi } from "./api/hooks";
import type { LabMe } from "./api/types";
import { ToastProvider } from "./components/console";
import { AppBar, ConsolePage } from "./components/shell";
import { signOutNeon } from "./lib/auth";
import { AppRoutes } from "./routes";

export default function App() {
  const loc = useLocation();
  const login = loc.pathname === "/login";
  if (login) {
    return (
      <ToastProvider>
        <AppBar />
        <main className="app-main">
          <AppRoutes />
        </main>
      </ToastProvider>
    );
  }
  return <Console />;
}

/** 进后台之前先问"我是谁"：没登录的 401 由 api() 跳到登录页；登录了但不是成员（或停用了）也送到登录页（那里填邀请码）。 */
function Console() {
  const me = useApi<LabMe>("/lab/me");
  const notMember = me.data !== undefined && !me.data.member;
  useEffect(() => {
    if (notMember) location.assign(`${LOGIN}?next=${encodeURIComponent(location.pathname + location.search)}`);
  }, [notMember]);
  const signOut = async () => {
    setToken(null);
    if (me.data?.kind === "member") await signOutNeon();
    location.assign(LOGIN);
  };
  return (
    <ToastProvider>
      <ConsolePage me={me.data} onSignOut={me.data && me.data.kind !== "local" ? () => void signOut() : undefined}>
        <AppRoutes />
      </ConsolePage>
    </ToastProvider>
  );
}
