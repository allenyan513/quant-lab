/** The dashboard (/dashboard/...). Sign-in lives on the public site (/login, src/site/Auth.tsx).
 *
 * The gate: nothing of the dashboard (frame, nav, page requests) is shown until "who am I" (/api/lab/me) says this is a lab member.
 *   not signed in (401)          -> /login?next=<this page>      (api() does the redirect)
 *   signed in, not in the lab    -> /login?next=..., which says why: enter the email code, or the account is disabled
 *   another failure              -> the error and a retry
 *   a member                     -> the dashboard, with `me` provided to every page (components/me.tsx) */
import { useEffect } from "react";
import { LOGIN, setToken } from "./api/client";
import { useApi } from "./api/hooks";
import type { LabMe } from "./api/types";
import { ErrorBox, ToastProvider } from "./components/console";
import { MeContext } from "./components/me";
import { ConsolePage } from "./components/shell";
import { PageSection } from "./design/public-chrome";
import { Loading } from "./design/ui";
import { signOutNeon } from "./lib/auth";
import { AppRoutes } from "./routes";

/** Sign out: forget the master token if this browser holds one, end the Neon session, back to the homepage. */
export async function signOut(me?: LabMe): Promise<void> {
  setToken(null);
  if (me?.kind === "member") await signOutNeon();
  location.assign("/");
}

export default function App() {
  const me = useApi<LabMe>("/lab/me");
  const out = me.data !== undefined && !me.data.member;
  useEffect(() => {
    if (out) location.assign(`${LOGIN}?next=${encodeURIComponent(location.pathname + location.search)}`);
  }, [out]);

  if (!me.data || out) {
    const signedOut = me.error?.status === 401;
    return (
      <main className="app-main">
        <PageSection pad="page">
          {me.error && !signedOut ? <ErrorBox error={me.error} retry={me.reload} /> : <Loading what={signedOut || out ? "the sign-in page" : "your sign-in"} />}
        </PageSection>
      </main>
    );
  }
  const onSignOut = me.data.kind !== "local" ? () => void signOut(me.data) : undefined;
  return (
    <MeContext.Provider value={me.data}>
      <ToastProvider>
        <ConsolePage me={me.data} onSignOut={onSignOut}>
          <AppRoutes me={me.data} onSignOut={onSignOut} />
        </ConsolePage>
      </ToastProvider>
    </MeContext.Provider>
  );
}
