import { Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import { StrategyLayout } from "./components/StrategyLayout";
import { PageSection } from "./design/public-chrome";
import { Empty } from "./design/ui";
import { DEFAULT_PRODUCT, strategyPath } from "./lib/product";
import BacktestCompare from "./pages/BacktestCompare";
import BacktestDetail from "./pages/BacktestDetail";
import Backtests from "./pages/Backtests";
import Data from "./pages/Data";
import DataChecks from "./pages/DataChecks";
import DataReview from "./pages/DataReview";
import Grades from "./pages/Grades";
import GradesCompare from "./pages/GradesCompare";
import Login from "./pages/Login";
import TeamStrategy from "./pages/TeamStrategy";
import Scores from "./pages/Scores";
import Overview from "./pages/Overview";
import Research from "./pages/Research";
import RunDetail from "./pages/RunDetail";
import Runs from "./pages/Runs";
import Security from "./pages/Security";
import Strategies from "./pages/Strategies";
import StrategyDetail from "./pages/StrategyDetail";
import StrategyHome from "./pages/StrategyHome";
import StudyDetail from "./pages/StudyDetail";
import Ticker from "./pages/Ticker";

/** Old addresses (before 2026-11-22 pages were organised by function, with no strategy level) redirect to the new ones. `to` starting with / means a shared page; otherwise it is a section inside a strategy.
 * The ?product= in the old address decides which strategy to go to; with none, it is the long-term grades. */
function Old({ to }: { to: string }) {
  const rest = useParams()["*"];
  const { search } = useLocation();
  const q = new URLSearchParams(search);
  const product = q.get("product") ?? DEFAULT_PRODUCT;
  const tail = rest ? `/${rest}` : "";
  if (to.startsWith("/")) return <Navigate to={`${to}${tail}${search}`} replace />;
  q.delete("product");
  const left = q.toString();
  return <Navigate to={`${strategyPath(product)}/${to}${tail}${left ? `?${left}` : ""}`} replace />;
}

/** Address structure (Allen 2026-11-22):
 *    /                    Overview: strategy list and today's status
 *    /s/<strategy>/...    One strategy: summary, grades, scores, research, backtests (and algorithm), runs
 *    /strategy/<name>     One registered strategy (registered with `ql new`): author, description, every backtest
 *    /data, /factors, /daily   Shared by all strategies: data, factor library, daily runs */
export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Overview />} />
      <Route path="/login" element={<Login />} />

      <Route path="/s/:product" element={<StrategyLayout />}>
        <Route index element={<StrategyHome />} />
        <Route path="grades" element={<Grades />} />
        <Route path="grades/compare" element={<GradesCompare />} />
        <Route path="grades/:asOf/:model" element={<Grades />} />
        <Route path="tickers" element={<Ticker />} />
        <Route path="tickers/:ticker" element={<Ticker />} />
        <Route path="scores" element={<Scores />} />
        <Route path="versions" element={<Navigate to="../scores" replace />} />
        <Route path="models" element={<Navigate to="../scores" replace />} />
        <Route path="research" element={<Research />} />
        <Route path="backtests" element={<Backtests />} />
        <Route path="backtests/compare" element={<BacktestCompare />} />
        <Route path="backtests/:runId" element={<BacktestDetail />} />
        <Route path="algorithms" element={<Strategies />} />
        <Route path="algorithms/:name" element={<StrategyDetail />} />
        <Route path="runs" element={<Runs />} />
      </Route>

      <Route path="/strategy/:name" element={<TeamStrategy />} />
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
      <Route path="/grades/*" element={<Old to="grades" />} />
      <Route path="/tickers/*" element={<Old to="tickers" />} />
      <Route path="/models" element={<Old to="scores" />} />
      <Route path="/backtests/*" element={<Old to="backtests" />} />
      <Route path="/strategies/*" element={<Old to="algorithms" />} />
      <Route path="/research/studies/*" element={<Old to="/studies" />} />
      <Route path="/research" element={<Old to="/factors" />} />
      <Route path="/runs/*" element={<Old to="/daily" />} />
      <Route path="*" element={<PageSection pad="page"><Empty>No such page. Use the navigation on the left.</Empty></PageSection>} />
    </Routes>
  );
}
