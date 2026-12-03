import { Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import { CodeLines } from "./components/console";
import { PageHead, PageSection } from "./design/public-chrome";
import { Empty } from "./design/ui";
import BacktestDetail from "./pages/BacktestDetail";
import Data from "./pages/Data";
import DataChecks from "./pages/DataChecks";
import DataReview from "./pages/DataReview";
import Overview from "./pages/Overview";
import { FeaturesPage, StudiesPage } from "./pages/Research";
import RunDetail from "./pages/RunDetail";
import Pipeline from "./pages/Pipeline";
import Security from "./pages/Security";
import StudyDetail from "./pages/StudyDetail";
import TeamStrategy, { NewStrategyNote } from "./pages/TeamStrategy";
import Users from "./pages/Users";
import Account from "./pages/Account";
import type { LabMe } from "./api/types";

/** An old address: keep the part after the prefix and the query (filters) and move it under `to`. */
function Moved({ to }: { to: string }) {
  const rest = useParams()["*"];
  const { search } = useLocation();
  return <Navigate to={`${rest ? `${to}/${rest}` : to}${search}`} replace />;
}

/** The old algorithm page: the strategy's Code tab now. */
function ToCode() {
  const { name = "" } = useParams();
  return <Navigate to={`/strategy/${encodeURIComponent(name)}/code`} replace />;
}

/** "+ New strategy" in the left nav: strategies come from git, so this page says how. */
function NewStrategy() {
  return (
    <>
      <PageHead title="New strategy" lede="A strategy is a folder strategies/<name>/ in git. Your laptop's site shows it as soon as the folder exists; the online site once it is on main." />
      <PageSection pad="bottom">
        <div className="cx-stack cx-measure">
          <NewStrategyNote />
          <CodeLines
            lines={[
              'uv run ql new my_idea --description "How it makes money"   # writes strategies/my_idea/ (the folder name is its name)',
              "uv run ql backtest run my_idea                                           # try it on your machine (dates are in main.py)",
              "git switch -c feature/my-idea && git add strategies/my_idea && git commit   # then a PR into dev",
            ]}
          />
        </div>
      </PageSection>
    </>
  );
}

/** Sign-in moved to the public site: an old /dashboard/login link goes there. */
function ToLogin() {
  location.replace(`/login${location.search}`);
  return null;
}

/** Address structure, under /dashboard (2026-11-28; before that /console. 2026-11-27: grades and the /s/<product> section are gone):
 *    /                    Overview: needs you, every strategy, data (2026-12-01)
 *    /strategy/<name>[/backtests|/paper-trade|/live-trade|/outputs]   One strategy (= a project, strategies/<name>/; 2026-12-01): Code (the
 *                         default; /code too), Backtests, Paper trade (PaperTrade.tsx), Live trade (not built yet), Outputs (daily result files; /results redirects)
 *    /strategy/<name>/backtests/<runId>             One backtest, under its strategy (the old /backtests/<runId> shows the same page)
 *    The old /backtests list and /algorithms pages are gone (2026-11-28): /algorithms/<name> goes to the strategy's Code tab
 *    /features, /studies[/<id>]   The feature library (in the sidebar's Data group; /factors redirects) and every study (reached from Features)
 *    /data                Data (tabs: datasets, versions, checks, review, security)
 *    /pipeline[/records[/<runId>]]   System > Pipeline (2026-12-03): Tonight (the scheduled calls of one night, ?night=) and Records (every
 *                         run record; was Daily runs at /daily, which redirects)
 *    /users               System > Users: accounts and roles (the users permission)
 *    /account             Who is signed in, what the role allows, sign out */
export function AppRoutes({ me, onSignOut }: { me: LabMe; onSignOut?: () => void }) {
  return (
    <Routes>
      <Route path="/" element={<Overview />} />
      <Route path="/login" element={<ToLogin />} />

      <Route path="/new-strategy" element={<NewStrategy />} />
      <Route path="/strategy/:name" element={<TeamStrategy />} />
      <Route path="/strategy/:name/backtests/:runId" element={<BacktestDetail />} />
      <Route path="/strategy/:name/:tab" element={<TeamStrategy />} />
      <Route path="/backtests/:runId" element={<BacktestDetail />} />
      <Route path="/data" element={<Data />} />
      <Route path="/data/versions" element={<Data />} />
      <Route path="/data/checks" element={<DataChecks />} />
      <Route path="/data/review" element={<DataReview />} />
      <Route path="/data/securities" element={<Security />} />
      <Route path="/data/securities/:symbol" element={<Security />} />
      <Route path="/features" element={<FeaturesPage />} />
      <Route path="/studies" element={<StudiesPage />} />
      <Route path="/studies/:runId" element={<StudyDetail />} />
      <Route path="/pipeline" element={<Pipeline />} />
      <Route path="/pipeline/records" element={<Pipeline />} />
      <Route path="/pipeline/records/:runId" element={<RunDetail />} />
      <Route path="/users" element={<Users me={me} />} />
      <Route path="/account" element={<Account me={me} onSignOut={onSignOut} />} />

      <Route path="/overview" element={<Navigate to="/" replace />} />
      <Route path="/backtests" element={<Navigate to="/" replace />} />
      <Route path="/algorithms" element={<Navigate to="/" replace />} />
      <Route path="/algorithms/:name" element={<ToCode />} />
      <Route path="/strategies/*" element={<Navigate to="/" replace />} />
      <Route path="/research/studies/*" element={<Moved to="/studies" />} />
      <Route path="/research" element={<Navigate to="/features" replace />} />
      <Route path="/factors" element={<Navigate to="/features" replace />} />
      <Route path="/runs/*" element={<Moved to="/pipeline/records" />} />
      <Route path="/daily/*" element={<Moved to="/pipeline/records" />} />
      <Route path="*" element={<PageSection pad="page"><Empty>No such page. Use the navigation on the left.</Empty></PageSection>} />
    </Routes>
  );
}
