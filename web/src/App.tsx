/** Outer frame (top bar + page, no footer) and routes. The login page only has the wordmark in the top bar. */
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

/** Ask "who am I" before entering the console: a 401 for a signed-out user sends them to the login page via api(); signed in but not a member (or disabled) also goes to the login page (where the invite code is entered). */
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
