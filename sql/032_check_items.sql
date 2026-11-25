-- 检查结果带上卡住的具体东西（jsonb 数组，每条一个对象），后台照着列出来让人判。
-- 现在只有 splits.consistent 给：{kind: "split", sid, symbol, day, ratio, close, prev_close, move}。
-- 卡住的拆股可能只在那次没提交的数据里，事后从数据目录算不出来，所以检查时存下来。
alter table data_checks add column items jsonb;
