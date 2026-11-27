import { Navigate, Route, Routes, useParams } from "react-router-dom";
import { PageSection } from "./design/public-chrome";
import { Empty } from "./design/ui";
import BacktestCompare from "./pages/BacktestCompare";
import BacktestDetail from "./pages/BacktestDetail";
import Backtests from "./pages/Backtests";
import Data from "./pages/Data";
import DataChecks from "./pages/DataChecks";
import DataReview from "./pages/DataReview";
import Login from "./pages/Login";
import Overview from "./pages/Overview";
import Research from "./pages/Research";
import RunDetail from "./pages/RunDetail";
import Runs from "./pages/Runs";
import Security from "./pages/Security";
import Strategies from "./pages/Strategies";
import StrategyDetail from "./pages/StrategyDetail";
import StudyDetail from "./pages/StudyDetail";
import TeamStrategy from "./pages/TeamStrategy";

/** An old address: keep the part after the prefix and move it under `to`. */
function Moved({ to }: { to: string }) {
  const rest = useParams()["*"];
  return <Navigate to={rest ? `${to}/${rest}` : to} replace />;
}

/** Address structure (2026-11-27: grades and the /s/<product> section are gone; every strategy is an ordinary strategy):
 *    /                    Overview: strategies and today's results, data, the 45-day board
 *    /strategy/<name>     One strategy (registered with `ql new` or live): latest daily result, every backtest
 *    /backtests/...       Backtest list, compare, one backtest (all strategies)
 *    /algorithms/...      The algorithm files under strategies/ (read only)
 *    /data, /factors, /studies/<id>, /daily   Shared by all strategies: data, factor library and studies, daily runs */
export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Overview />} />
      <Route path="/login" element={<Login />} />

      <Route path="/strategy/:name" element={<TeamStrategy />} />
      <Route path="/backtests" element={<Backtests />} />
      <Route path="/backtests/compare" element={<BacktestCompare />} />
      <Route path="/backtests/:runId" element={<BacktestDetail />} />
      <Route path="/algorithms" element={<Strategies />} />
      <Route path="/algorithms/:name" element={<StrategyDetail />} />
      <Route path="/data" element={<Data />} />
      <Route path="/data/versions" element={<Data />} />
      <Route path="/data/checks" element={<DataChecks />} />
      <Route path="/data/review" element={<DataReview />} />
      <Route path="/data/securities" element={<Security />} />
      <Route path="/data/securities/:symbol" element={<Security />} />
      <Route path="/factors" element={<Research />} />
      <Route path="/studies/:runId" element={<StudyDetail />} />
      <Route path="/daily" element={<Runs />} />
      <Route path="/daily/:runId" element={<RunDetail />} />

      <Route path="/overview" element={<Navigate to="/" replace />} />
      <Route path="/strategies/*" element={<Moved to="/algorithms" />} />
      <Route path="/research/studies/*" element={<Moved to="/studies" />} />
      <Route path="/research" element={<Navigate to="/factors" replace />} />
      <Route path="/runs/*" element={<Moved to="/daily" />} />
      <Route path="*" element={<PageSection pad="page"><Empty>No such page. Use the navigation on the left.</Empty></PageSection>} />
    </Routes>
  );
}
