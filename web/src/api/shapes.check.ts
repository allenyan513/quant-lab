/** Makes tsc check that the backend samples (tests/web/shapes/; backend tests guarantee the API output matches them) fit the types in types.ts.
 * Not part of the bundle (nothing imports it), only checked by `tsc --noEmit`.
 * After JSON import strings are all plain string, so first widen the literals in the types ("S", "failed"...) to string and then compare. */
import type * as T from "./types";
import backtest from "../../../tests/web/shapes/backtest.json";
import backtestInsights from "../../../tests/web/shapes/backtest_insights.json";
import backtests from "../../../tests/web/shapes/backtests.json";
import charts from "../../../tests/web/shapes/charts.json";
import dataBlocked from "../../../tests/web/shapes/data_blocked.json";
import dataQuarantine from "../../../tests/web/shapes/data_quarantine.json";
import dataChecks from "../../../tests/web/shapes/data_checks.json";
import dataIssues from "../../../tests/web/shapes/data_issues.json";
import dataReviews from "../../../tests/web/shapes/data_reviews.json";
import dataSuspects from "../../../tests/web/shapes/data_suspects.json";
import dataTables from "../../../tests/web/shapes/data_tables.json";
import dataVersions from "../../../tests/web/shapes/data_versions.json";
import dataWindow from "../../../tests/web/shapes/data_window.json";
import evaluation from "../../../tests/web/shapes/evaluation.json";
import features from "../../../tests/web/shapes/features.json";
import log from "../../../tests/web/shapes/log.json";
import overview from "../../../tests/web/shapes/overview.json";
import labMe from "../../../tests/web/shapes/lab_me.json";
import labUsers from "../../../tests/web/shapes/lab_users.json";
import teamStrategies from "../../../tests/web/shapes/team_strategies.json";
import teamStrategy from "../../../tests/web/shapes/team_strategy.json";
import teamCurves from "../../../tests/web/shapes/team_curves.json";
import resultIndex from "../../../tests/web/shapes/result_index.json";
import resultFile from "../../../tests/web/shapes/result_file.json";
import paper from "../../../tests/web/shapes/paper.json";
import paperDay from "../../../tests/web/shapes/paper_day.json";
import paperLog from "../../../tests/web/shapes/paper_log.json";
import paperOrders from "../../../tests/web/shapes/paper_orders.json";
import pipeline from "../../../tests/web/shapes/pipeline.json";
import run from "../../../tests/web/shapes/run.json";
import runs from "../../../tests/web/shapes/runs.json";
import security from "../../../tests/web/shapes/security.json";
import studies from "../../../tests/web/shapes/studies.json";
import study from "../../../tests/web/shapes/study.json";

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
check<T.InsightDay>(backtestInsights);
check<T.Backtests>(backtests as unknown as Widen<T.Backtests>);          // params differ per strategy: JSON infers a union with `top?: undefined`
check<T.Charts>(charts as unknown as Widen<T.Charts>);              // pairs of [date, value]; JSON cannot infer a tuple
check<T.Blocked>(dataBlocked);
check<T.Checks>(dataChecks);
check<T.Issues>(dataIssues);
check<T.Reviews>(dataReviews);
check<T.Suspects>(dataSuspects);
check<T.Quarantine>(dataQuarantine);
check<T.Tables>(dataTables);
check<T.Versions>(dataVersions);
check<T.Window>(dataWindow);
check<T.Evaluation>(evaluation);
check<T.Features>(features);
check<T.Log>(log);
check<T.Overview>(overview);
check<T.LabMe>(labMe);
check<T.LabUsers>(labUsers);
check<T.TeamStrategies>(teamStrategies);
check<T.TeamStrategyDetail>(teamStrategy);
check<T.TeamCurves>(teamCurves);
check<T.ResultIndex>(resultIndex);
check<T.ResultFile>(resultFile);
check<T.Paper>(paper as unknown as Widen<T.Paper>);                 // chart points are [date, value] pairs; JSON cannot infer a tuple
check<T.PaperDay>(paperDay);
check<T.Pipeline>(pipeline);
check<T.Log>(paperLog);                                            // the same shapes as a backtest's log and orders
check<T.Orders>(paperOrders);
check<T.Run>(run);
check<T.Runs>(runs);
check<T.Security>(security);
check<T.Studies>(studies);
check<T.Study>(study);
