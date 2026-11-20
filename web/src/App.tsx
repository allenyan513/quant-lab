/** 外框（顶栏 + 页面，没有页脚）和路由。登录页只有顶栏的字标。 */
import { useLocation } from "react-router-dom";
import { post } from "./api/client";
import { useApi } from "./api/hooks";
import type { Me } from "./api/types";
import { ToastProvider } from "./components/console";
import { AppBar, ConsolePage } from "./components/shell";
import { AppRoutes } from "./routes";

export default function App() {
  const loc = useLocation();
  const login = loc.pathname === "/login";
  const me = useApi<Me>(login ? null : "/me");
  const signOut = async () => {
    await post("/logout");
    location.assign("/console/login");
  };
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
  return (
    <ToastProvider>
      <ConsolePage onSignOut={me.data?.auth ? signOut : undefined}>
        <AppRoutes />
      </ConsolePage>
    </ToastProvider>
  );
}
