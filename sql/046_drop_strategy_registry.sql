-- Strategies come from the code (Allen 2026-11-29): a site lists the folders in its own strategies/ (title, author, description in each
-- config.json), so a strategy shows on a laptop as soon as it is written and online once it is on main. Backtests run on laptops only.
-- Gone with that: the registry (039, written by ql new), the site-written cloud strategies (044, 045: never released) and the column for
-- their version. Backtests stay in experiments, by strategy name, as before.
-- Run it AFTER the release that stops reading strategy_registry is live: the code before it reads this table.
drop table strategy_code;
drop table strategy_registry;
alter table experiments drop column strategy_version;
