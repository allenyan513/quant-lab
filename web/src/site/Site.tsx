/** The public site at the root of lab.sweetvaluelab.com: the homepage and the sign-in pages. The dashboard (/dashboard/...) is a separate
 * router with its own basename (src/App.tsx); main.tsx picks one by the address, and links between the two are plain <a href>. */
import { Route, Routes } from "react-router-dom";
import { PageSection } from "../design/public-chrome";
import { Empty } from "../design/ui";
import { ForgotPassword, Login, ResetPassword, Signup } from "./Auth";
import { SitePage } from "./chrome";
import Home from "./Home";

export default function Site() {
  return (
    <Routes>
      <Route path="/" element={<Home />} />
      <Route path="/login" element={<Login />} />
      <Route path="/signup" element={<Signup />} />
      <Route path="/forgot-password" element={<ForgotPassword />} />
      <Route path="/reset-password" element={<ResetPassword />} />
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
