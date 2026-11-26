/** Makes tsc check that the backend samples (tests/web/shapes/; backend tests guarantee the API output matches them) fit the types in types.ts.
 * Not part of the bundle (nothing imports it), only checked by `tsc --noEmit`.
 * After JSON import strings are all plain string, so first widen the literals in the types ("S", "failed"...) to string and then compare. */
import type * as T from "./types";
import backtest from "../../../tests/web/shapes/backtest.json";
import backtestCompare from "../../../tests/web/shapes/backtest_compare.json";
import backtestInsights from "../../../tests/web/shapes/backtest_insights.json";
import backtests from "../../../tests/web/shapes/backtests.json";
import charts from "../../../tests/web/shapes/charts.json";
import dataBlocked from "../../../tests/web/shapes/data_blocked.json";
import dataChecks from "../../../tests/web/shapes/data_checks.json";
import dataIssues from "../../../tests/web/shapes/data_issues.json";
import dataReviews from "../../../tests/web/shapes/data_reviews.json";
import dataSuspects from "../../../tests/web/shapes/data_suspects.json";
import dataTables from "../../../tests/web/shapes/data_tables.json";
import dataVersions from "../../../tests/web/shapes/data_versions.json";
import dataWindow from "../../../tests/web/shapes/data_window.json";
import evaluation from "../../../tests/web/shapes/evaluation.json";
import factors from "../../../tests/web/shapes/factors.json";
import gradesCompare from "../../../tests/web/shapes/grades_compare.json";
import gradesDay from "../../../tests/web/shapes/grades_day.json";
import gradesDays from "../../../tests/web/shapes/grades_days.json";
import log from "../../../tests/web/shapes/log.json";
import models from "../../../tests/web/shapes/models.json";
import overview from "../../../tests/web/shapes/overview.json";
import labMe from "../../../tests/web/shapes/lab_me.json";
import teamStrategies from "../../../tests/web/shapes/team_strategies.json";
import teamStrategy from "../../../tests/web/shapes/team_strategy.json";
import teamCurves from "../../../tests/web/shapes/team_curves.json";
import run from "../../../tests/web/shapes/run.json";
import runs from "../../../tests/web/shapes/runs.json";
import scores from "../../../tests/web/shapes/scores.json";
import versionScores from "../../../tests/web/shapes/version_scores.json";
import security from "../../../tests/web/shapes/security.json";
import strategies from "../../../tests/web/shapes/strategies.json";
import products from "../../../tests/web/shapes/products.json";
import studies from "../../../tests/web/shapes/studies.json";
import study from "../../../tests/web/shapes/study.json";
import ticker from "../../../tests/web/shapes/ticker.json";

type Widen<X> = X extends string
  ? string
  : X extends number
    ? number
    : X extends boolean
      ? boolean
      : X extends readonly (infer U)[]
        ? Widen<U>[]
        : X extends object
          ? { [K in keyof X]: Widen<X[K]> }
          : X;

function check<X>(sample: Widen<X>): void {
  void sample;
}

check<T.Backtest>(backtest);
check<T.BacktestCompare>(backtestCompare);
check<T.InsightDay>(backtestInsights);
check<T.Backtests>(backtests as unknown as Widen<T.Backtests>);          // params differ per strategy: JSON infers a union with `top?: undefined`
check<T.Charts>(charts as unknown as Widen<T.Charts>);              // pairs of [date, value]; JSON cannot infer a tuple
check<T.Blocked>(dataBlocked);
check<T.Checks>(dataChecks);
check<T.Issues>(dataIssues);
check<T.Reviews>(dataReviews);
check<T.Suspects>(dataSuspects);
check<T.Tables>(dataTables);
check<T.Versions>(dataVersions);
check<T.Window>(dataWindow);
check<T.Evaluation>(evaluation);
check<T.Factors>(factors);
check<T.Compare>(gradesCompare);
check<T.GradeDay>(gradesDay);
check<T.GradeDays>(gradesDays);
check<T.Log>(log);
check<T.Models>(models);
check<T.Overview>(overview);
check<T.LabMe>(labMe);
check<T.TeamStrategies>(teamStrategies);
check<T.TeamStrategyDetail>(teamStrategy);
check<T.TeamCurves>(teamCurves);
check<T.Run>(run);
check<T.Runs>(runs);
check<T.Scores>(scores);
check<T.VersionScores>(versionScores);
check<T.Security>(security);
check<T.Strategies>(strategies as unknown as Widen<T.Strategies>);       // same: params differ per strategy
check<T.Studies>(studies);
check<T.ProductList>(products);
check<T.Study>(study);
check<T.TickerHistory>(ticker);
