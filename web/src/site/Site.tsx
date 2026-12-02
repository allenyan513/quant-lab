/** The public site at the root of lab.sweetvaluelab.com: the homepage, the sign-in pages and the docs (/docs, src/docs/; loaded only there). The dashboard (/dashboard/...) is a separate
 * router with its own basename (src/App.tsx); main.tsx picks one by the address, and links between the two are plain <a href>. */
import { lazy, Suspense } from "react";
import { Route, Routes } from "react-router-dom";
import { PageSection } from "../design/public-chrome";
import { Empty } from "../design/ui";
import { ForgotPassword, Login, ResetPassword, Signup } from "./Auth";
import { SitePage } from "./chrome";
import Home from "./Home";

const Docs = lazy(() => import("../docs/Docs"));

export default function Site() {
  return (
    <Routes>
      <Route path="/" element={<Home />} />
      <Route path="/login" element={<Login />} />
      <Route path="/signup" element={<Signup />} />
      <Route path="/forgot-password" element={<ForgotPassword />} />
      <Route path="/reset-password" element={<ResetPassword />} />
      <Route path="/docs/*" element={<Suspense fallback={null}><Docs /></Suspense>} />
      <Route
        path="*"
        element={
          <SitePage>
            <PageSection pad="page">
              <Empty>No such page.</Empty>
            </PageSection>
          </SitePage>
        }
      />
    </Routes>
  );
}
