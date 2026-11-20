import { Navigate, Route, Routes } from "react-router-dom";
import { Empty } from "./design/ui";
import { PageSection } from "./design/public-chrome";
import BacktestCompare from "./pages/BacktestCompare";
import BacktestDetail from "./pages/BacktestDetail";
import BacktestNew from "./pages/BacktestNew";
import Backtests from "./pages/Backtests";
import Data from "./pages/Data";
import DataChecks from "./pages/DataChecks";
import DataReview from "./pages/DataReview";
import Grades from "./pages/Grades";
import GradesCompare from "./pages/GradesCompare";
import Login from "./pages/Login";
import Models from "./pages/Models";
import Overview from "./pages/Overview";
import Research from "./pages/Research";
import RunDetail from "./pages/RunDetail";
import Runs from "./pages/Runs";
import Security from "./pages/Security";
import Strategies from "./pages/Strategies";
import StrategyDetail from "./pages/StrategyDetail";
import StudyDetail from "./pages/StudyDetail";
import Ticker from "./pages/Ticker";


export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Overview />} />
      <Route path="/login" element={<Login />} />
      <Route path="/grades" element={<Grades />} />
      <Route path="/grades/compare" element={<GradesCompare />} />
      <Route path="/grades/:asOf/:model" element={<Grades />} />
      <Route path="/tickers" element={<Ticker />} />
      <Route path="/tickers/:ticker" element={<Ticker />} />
      <Route path="/models" element={<Models />} />
      <Route path="/runs" element={<Runs />} />
      <Route path="/runs/:runId" element={<RunDetail />} />
      <Route path="/backtests" element={<Backtests />} />
      <Route path="/backtests/new" element={<BacktestNew />} />
      <Route path="/backtests/compare" element={<BacktestCompare />} />
      <Route path="/backtests/:runId" element={<BacktestDetail />} />
      <Route path="/strategies" element={<Strategies />} />
      <Route path="/strategies/:name" element={<StrategyDetail />} />
      <Route path="/data" element={<Data />} />
      <Route path="/data/versions" element={<Data />} />
      <Route path="/data/checks" element={<DataChecks />} />
      <Route path="/data/review" element={<DataReview />} />
      <Route path="/data/securities" element={<Security />} />
      <Route path="/data/securities/:symbol" element={<Security />} />
      <Route path="/research" element={<Research />} />
      <Route path="/research/studies/:runId" element={<StudyDetail />} />
      <Route path="/overview" element={<Navigate to="/" replace />} />
      <Route path="*" element={<PageSection pad="page"><Empty>没有这个页面。从顶栏的导航进去。</Empty></PageSection>} />
    </Routes>
  );
}
