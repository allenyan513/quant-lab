/** 外框（顶栏 + 页面，没有页脚）和路由。登录页只有顶栏的字标。 */
import { useLocation } from "react-router-dom";
import { getToken, LOGIN, setToken } from "./api/client";
import { ToastProvider } from "./components/console";
import { AppBar, ConsolePage } from "./components/shell";
import { AppRoutes } from "./routes";

export default function App() {
  const loc = useLocation();
  const login = loc.pathname === "/login";
  const signOut = () => {
    setToken(null);
    location.assign(LOGIN);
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
      <ConsolePage onSignOut={getToken() ? signOut : undefined}>
        <AppRoutes />
      </ConsolePage>
    </ToastProvider>
  );
}
