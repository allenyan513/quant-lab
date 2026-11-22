/** 让 tsc 检查后端的样例（tests/m6_web/shapes/，后端测试保证接口的返回和它一致）符合 types.ts 里的类型。
 *  不进打包（没有地方 import 它），只在 `tsc --noEmit` 时检查。
 *  JSON 导入后字符串都是 string，所以先把类型里的字面量（"S"、"failed"……）放宽成 string 再比。 */
import type * as T from "./types";
import backtest from "../../../tests/m6_web/shapes/backtest.json";
import backtestCompare from "../../../tests/m6_web/shapes/backtest_compare.json";
import backtestGrades from "../../../tests/m6_web/shapes/backtest_grades.json";
import backtests from "../../../tests/m6_web/shapes/backtests.json";
import charts from "../../../tests/m6_web/shapes/charts.json";
import dataChecks from "../../../tests/m6_web/shapes/data_checks.json";
import dataIssues from "../../../tests/m6_web/shapes/data_issues.json";
import dataReviews from "../../../tests/m6_web/shapes/data_reviews.json";
import dataSuspects from "../../../tests/m6_web/shapes/data_suspects.json";
import dataTables from "../../../tests/m6_web/shapes/data_tables.json";
import dataVersions from "../../../tests/m6_web/shapes/data_versions.json";
import dataWindow from "../../../tests/m6_web/shapes/data_window.json";
import evaluation from "../../../tests/m6_web/shapes/evaluation.json";
import factors from "../../../tests/m6_web/shapes/factors.json";
import gradesCompare from "../../../tests/m6_web/shapes/grades_compare.json";
import gradesDay from "../../../tests/m6_web/shapes/grades_day.json";
import gradesDays from "../../../tests/m6_web/shapes/grades_days.json";
import job from "../../../tests/m6_web/shapes/job.json";
import log from "../../../tests/m6_web/shapes/log.json";
import me from "../../../tests/m6_web/shapes/me.json";
import models from "../../../tests/m6_web/shapes/models.json";
import overview from "../../../tests/m6_web/shapes/overview.json";
import run from "../../../tests/m6_web/shapes/run.json";
import runs from "../../../tests/m6_web/shapes/runs.json";
import security from "../../../tests/m6_web/shapes/security.json";
import strategies from "../../../tests/m6_web/shapes/strategies.json";
import products from "../../../tests/m6_web/shapes/products.json";
import studies from "../../../tests/m6_web/shapes/studies.json";
import study from "../../../tests/m6_web/shapes/study.json";
import ticker from "../../../tests/m6_web/shapes/ticker.json";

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
check<T.Payload>(backtestGrades);
check<T.Backtests>(backtests);
check<T.Charts>(charts as unknown as Widen<T.Charts>);              // [日期, 数值] 的对，JSON 推不出元组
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
check<T.Job>(job);
check<T.Log>(log);
check<T.Me>(me);
check<T.Models>(models);
check<T.Overview>(overview);
check<T.Run>(run);
check<T.Runs>(runs);
check<T.Security>(security);
check<T.Strategies>(strategies);
check<T.Studies>(studies);
check<T.ProductList>(products);
check<T.Study>(study);
check<T.TickerHistory>(ticker);
