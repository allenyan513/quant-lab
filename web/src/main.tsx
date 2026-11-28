/** Two apps in one build (2026-11-28): the public site at the root (homepage, sign-in pages; src/site/) and the dashboard under /dashboard
 * (src/App.tsx). Each is loaded only when its address is opened, so the homepage does not carry the dashboard's charts. */
import { lazy, StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { DASHBOARD } from "./lib/auth";
import "./design/terminal.css";

const Dashboard = lazy(() => import("./App"));
const Site = lazy(() => import("./site/Site"));

const inDashboard = location.pathname === DASHBOARD || location.pathname.startsWith(`${DASHBOARD}/`);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter basename={inDashboard ? DASHBOARD : undefined}>
      <Suspense fallback={null}>{inDashboard ? <Dashboard /> : <Site />}</Suspense>
    </BrowserRouter>
  </StrictMode>,
);
