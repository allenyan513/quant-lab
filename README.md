# quant-lab

自己的量化研究平台：FMP 数据，QuantConnect 写法的策略，给 sweetvaluelab.com 提供长期和短期的股票评级。

- 要做成什么：[docs/PRD.md](docs/PRD.md)
- 整体怎么搭：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- 开发怎么拆、进行到哪了：[docs/milestones/README.md](docs/milestones/README.md)
- 在这个仓库里干活的规则：[CLAUDE.md](CLAUDE.md)

```bash
uv sync
uv run ruff check && uv run pytest
uv run ql --help
```
