/** The dashboard (/dashboard/...): top bar + left nav + page. Sign-in lives on the public site (/login, src/site/Auth.tsx). */
import { useEffect } from "react";
import { LOGIN, setToken } from "./api/client";
import { useApi } from "./api/hooks";
import type { LabMe } from "./api/types";
import { ToastProvider } from "./components/console";
import { ConsolePage } from "./components/shell";
import { signOutNeon } from "./lib/auth";
import { AppRoutes } from "./routes";

/** Ask "who am I" before showing anything: signed out, api() sends a 401 to /login; signed in but not in the lab (email not verified, disabled)
 * also goes to /login, which says why. */
export default function App() {
  const me = useApi<LabMe>("/lab/me");
  const notMember = me.data !== undefined && !me.data.member;
  useEffect(() => {
    if (notMember) location.assign(`${LOGIN}?next=${encodeURIComponent(location.pathname + location.search)}`);
  }, [notMember]);
  const signOut = async () => {
    setToken(null);
    if (me.data?.kind === "member") await signOutNeon();
    location.assign("/");
  };
  return (
    <ToastProvider>
      <ConsolePage me={me.data} onSignOut={me.data && me.data.kind !== "local" ? () => void signOut() : undefined}>
        <AppRoutes me={me.data} />
      </ConsolePage>
    </ToastProvider>
  );
}
