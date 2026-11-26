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

/** 旧地址（2026-11-22 以前页面按功能分，没有策略这一层）跳到新地址。to 以 / 开头：共用的页面；否则是策略里的一段。
 *  旧地址里的 ?product= 决定去哪个策略，没有就是长期评级。 */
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

/** 地址的结构（Allen 2026-11-22）：
 *    /                    总览：策略列表和今天的状态
 *    /s/<策略>/…          一个策略：概况、评级、成绩、研究、回测（和算法）、运行
 *    /strategy/<名字>      一个登记的策略（ql new 登记）：作者、说明、每一次回测
 *    /data、/factors、/daily   所有策略共用：数据、因子库、每日运行 */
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
