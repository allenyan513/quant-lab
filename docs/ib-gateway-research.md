# IB Gateway API 调研：以后接模拟盘 / 实盘自动下单

> 2026-10-26 调研，只写文档，没有写代码，没有连账户。对应路线图 #37 里暂缓的 `IbkrBroker`，以及 #35（是否上真钱）。
> 文中标 **[待验证]** 的地方，是没在 IBKR 官方页面上确认、或者要在 Allen 的账户上实测的。

## 实测（2026-10-27，模拟盘 DUE632970，Gateway server version 178）

每日交易（`qf/live/daily.py`）接上以后，在 Allen 的模拟盘上实测到的：

- **Read-Only API 勾着时**，`ib_async` 以非只读方式连接，开机拉取挂单 / 已完成订单会超时；取消勾选以后连接 0.2 秒，一切正常。下单本来也需要取消勾选。
- **`reqCompletedOrders` 在这个 Gateway 上一直不回答**（只读和非只读都一样）。代码里不用它：订单状态 = 还挂着的订单（`reqAllOpenOrders`）+ 成交回报（`reqExecutions`）；连接时也不拉它（`fetchFields` 去掉 `ORDERS_COMPLETE`），并且设了 `RequestTimeout`，再有不回答的请求会报错，而不是卡住。
- 模拟盘**没有实时股票行情**（10089：需要另外订阅），**延迟 15 分钟的行情和日线历史可以用**。下单不需要行情：价格来自 FMP 的收盘价。在 Client Portal 里给模拟盘开某个功能时提示过"Your account is not currently eligible for this feature"，不影响下单。
- MOC 单在模拟盘上能不能下、成交价是不是收盘价：等第一次实际下单再补上。

## 0. 结论

1. **用 TWS API（socket）+ IB Gateway（macOS 桌面程序）+ Python 库 `ib_async`。** 这是个人账户最成熟的组合。Web API（Client Portal Gateway / OAuth）对个人账户的支持和稳定性都更差，FIX 是给机构的。
2. **我们的策略一个月只调一次仓，不需要 7×24 小时挂着 Gateway。** 调仓那天手动打开 Gateway、在手机上过一次 2FA、跑完就关。这样能绕开最麻烦的几件事：每周的人工重新认证、IBC 已经停止维护、Mac 睡眠和断电。
3. **`fill="next_close"` 正好对应收盘竞价单（MOC）。** 决策日收盘后算出订单，下一个交易日 15:50 ET 之前（NYSE 的截止时间；Nasdaq 是 15:55）提交 MOC 单，成交价就是回测里用的那个收盘价。这是实盘和回测最容易对上的一种下单方式。
4. **最大的风险不在 API，而在"下错单"**：连错账户（把模拟盘当实盘）、断线重连后重复下单、FMP 和 IBKR 的代码对不上、手滑的数量。这些都要在 `IbkrBroker` 里用硬性检查挡住，不能靠人记得。
5. **分四步走**：只读 → 模拟盘下单 → 模拟盘和 `PaperBroker` 并行几个月 → 小资金实盘（要等 #35 的决定）。每一步都由 Allen 触发；按设计文档第 9 节，**Claude 写代码，但不替你下单**。

## 1. 有哪几种 API

| | TWS API（socket） | Web API（Client Portal Gateway） | Web API（OAuth） | FIX |
|---|---|---|---|---|
| 怎么连 | 本机跑 TWS 或 IB Gateway，程序通过 TCP 连 `127.0.0.1:端口` | 本机跑一个 Java 网关，在浏览器里登录，然后调 REST / websocket | 直接调 IBKR 的服务器，不用本地程序 | 专线 / 第三方 |
| 适合谁 | 个人、量化、第三方平台（官方说法） | 轻量的网页应用 | 机构、第三方平台；个人账户能不能用 **[待验证]** | 机构，要另外付费 |
| 登录 | Gateway 登录一次，之后每天自动重启，每周人工认证一次 | 会话经常过期，社区报告实盘几分钟就掉 | 签名请求 | — |
| 限速 | 每秒 50 条（= 行情线数 / 2，默认 100 条行情线） | 每个用户每秒 50 个请求，超了返回 429，IP 关 10 分钟 | 同左 | Gateway 里每秒 250 条 |
| Python | `ib_async`（社区）或官方 `ibapi` | 自己写 HTTP | 自己写 | — |

**选 TWS API + IB Gateway。** IB Gateway 是 TWS 去掉图形交易界面的版本：内存小，不会因为没人操作而锁屏，专门用来给 API 用。Allen 已经有的 IBKR MCP 适合交互式查询，不适合放进自动下单的流程。

### Python 库

| 库 | 版本（2026-10） | 说明 |
|---|---|---|
| **`ib_async`** | 2.1.0（2025-12），Python ≥ 3.10 | `ib_insync` 的继任者。原作者 2024 年初去世，社区在 `ib-api-reloaded` 组织下继续维护，API 和 `ib_insync` 0.9.86 兼容。仓库 10/23 还有提交。**推荐。** |
| `ib_insync` | 0.9.86（2023-07） | 不再更新，不要用。 |
| 官方 `ibapi` | PyPI 上的 9.81.1 是 2020 年的旧版 | 新版（10.x）要从 IBKR 的 TWS API 下载页拿 zip 自己装。回调式写法，代码量大很多。只在 `ib_async` 缺功能时才考虑。 |

`ib_async` 把官方的回调接口包成同步 / asyncio 两种写法，自动维护持仓、订单、成交的状态。它跟着 IB Gateway 的版本走：Gateway 升级以后要留意兼容性。

## 2. 架构

```
qf paper run（决策日收盘后）
  └─ 目标权重 → 订单（股数）→ ledger/<策略>/orders/<日期>.csv     ← 已有
                                  │
                          IbkrBroker（新，ib_async）
                                  │  TCP 127.0.0.1:4002（模拟盘）/ 4001（实盘）
                          IB Gateway（Mac 上的桌面程序，Java）
                                  │
                          IBKR 服务器 → 交易所
```

- 默认端口：IB Gateway 模拟盘 **4002**、实盘 **4001**；TWS 是 7497 / 7496。端口可以改，**不能靠端口判断是模拟盘还是实盘**（见 4.1）。
- 一个 Gateway 同时只登录一个用户名（模拟盘和实盘是两个用户名），所以模拟盘和实盘要么分时用，要么开两个 Gateway。
- 数据仍然来自 FMP（`qf data update`），IBKR 只用来下单和查账户。IBKR 的历史数据有很严的限速（同样的请求 15 秒内不能重复，10 分钟内不超过 60 个，超了会被封 5 分钟），不适合当数据源。

## 3. 接入流程

### 3.1 账户（在 Client Portal 里做，Allen 手动）

1. **开模拟盘账户**：Client Portal → 设置 → Paper Trading Account。模拟盘有自己的用户名和密码，账户号以 **`DU`** 开头（实盘是 `U`）。可以重置资金。
2. **把行情共享给模拟盘**：同一个设置页里勾选共享实时行情，模拟盘就能用实盘账户已经订阅的行情，不用另外付费 **[待验证：在 Allen 的账户上看一眼]**。
3. **行情订阅**：MOC 单本身不需要实时行情。但要用 `whatIfOrder` 估算、或者下限价单时参考价格，就需要美股行情（Allen 已经订了期权包，股票行情是否包含在内 **[待验证]**）。注意身份要保持 **non-professional**，否则行情费会贵很多。
4. **行情同时只能在一个会话里用**：手机或网页上用同一个用户名看行情，Gateway 这边会收到"有竞争的实时会话"的错误（10197）。调仓那天别同时开手机 App 看行情；或者在 Client Portal 里加一个专门给 API 用的用户名（这个用户名的行情要单独订阅 **[待验证]**）。
5. **2FA**：用 IBKR Mobile（IB Key）。每次 Gateway 冷启动登录，手机都会弹一次确认。

### 3.2 安装 IB Gateway（macOS）

- 从 IBKR 官网下载 **IB Gateway Stable**，选 Apple Silicon 版。Stable 更新慢，Latest 功能新。两者都**不会自动更新**，要手动重装。
- IB Gateway 是图形界面的 Java 程序，**必须在已登录的 macOS 桌面会话里运行**，不能当成纯后台服务。
- IBKR 会定期停止支持太旧的版本，到时候会强制升级。升级以后先在模拟盘上跑一遍再用于实盘。

### 3.3 Gateway 设置（Configure → Settings）

| 设置 | 建议 | 原因 |
|---|---|---|
| API → Settings → Socket port | 模拟盘 4002 / 实盘 4001（默认） | 和代码里的端口一致 |
| **Read-Only API** | 第一阶段**保持勾选**；要下单时才取消 | 勾选时所有 API 下单都会被拒，是最便宜的保险 |
| Allow connections from localhost only | 勾选 | 不对局域网开放 |
| Trusted IPs | 只留 127.0.0.1 | 同上 |
| Master API client ID | 设一个固定值（比如 0） | 这个客户端能看到所有来源（包括手动下的）订单 |
| Precautionary Settings | 设置单笔最大金额、最大股数，**不要**勾选"Bypass Order Precautions for API Orders" | Gateway 一侧的防手滑，和代码里的检查是两道独立的防线 |
| Lock and Exit | 选 **Auto restart**，时间设在美股收盘后、我们不跑程序的时段 | 每天自动重启但不用重新登录 |
| Memory allocation | 按官方建议调大 | 默认值偏小，持仓、订单多了会卡 |

### 3.4 Mac 这一侧

只在调仓日用的话，下面这些大部分可以不管。要长期挂着时：

- 不要睡眠：系统设置里关掉自动睡眠，或者跑 `caffeinate -dimsu`；接电源。
- 关掉"自动安装 macOS 更新"引起的重启（重启以后 Gateway 不会自己起来）。
- FileVault 打开时，重启后要先人工输入开机密码，Gateway 才可能启动。
- 屏保锁屏不影响 Gateway，但注销用户会让 Gateway 退出。
- App Nap 会让后台程序变慢；IBKR 没有专门写 macOS 的说明，社区经验是让 Gateway 窗口保持在前台或者对它关掉 App Nap **[待验证]**。

### 3.5 代码大致长这样（只读阶段）

```python
from ib_async import IB, Stock

ib = IB()
ib.connect("127.0.0.1", 4002, clientId=17, readonly=True, timeout=10)

accounts = ib.managedAccounts()
assert all(a.startswith("DU") for a in accounts), f"不是模拟盘账户: {accounts}"

summary = {v.tag: v.value for v in ib.accountSummary() if v.currency == "USD"}
positions = ib.positions()

# FMP 代码 → IBKR 合约：用 conId 固定下来，存成一张对照表
[c] = ib.qualifyContracts(Stock("BRK B", "SMART", "USD"))   # FMP 写作 BRK-B
print(c.conId, c.primaryExchange)
ib.disconnect()
```

下单阶段（模拟盘）多出来的几步：

```python
from ib_async import Order

order = Order(action="BUY", totalQuantity=37, orderType="MOC", tif="DAY",
              orderRef="sue_large_caps:2026-10-30")      # 用决策日做幂等标记
state = ib.whatIfOrder(contract, order)                    # 先估算保证金和佣金，不下单
trade = ib.placeOrder(contract, order)
# 成交通过 trade.fillEvent / ib.execDetailsEvent 回来；佣金在 commissionReport 里
```

## 4. 风险点

### 4.1 下错单（最重要）

| 风险 | 怎么挡 |
|---|---|
| **把实盘当模拟盘**（端口、用户名搞混） | 连上以后检查 `managedAccounts()`：模拟盘必须以 `DU` 开头；实盘必须等于配置里写死的账户号。两种模式用不同的配置项和不同的命令，比如 `qf paper ibkr` 和 `qf live ibkr --confirm`。 |
| **重复下单**（断线重连、程序重跑、超时以后重试） | 每笔订单带 `orderRef = 策略:决策日`。下单前先查当天已有的未成交订单和成交，已经存在就不再下。**`placeOrder` 不要自动重试**，失败就停下来交给人。 |
| **数量错**（权重换股数出错、价格是旧的、账户金额读错） | 代码里设硬上限：单笔金额、单笔占账户比例、订单总数、总换手。超了直接报错退出，不提供"跳过检查"的参数。Gateway 的 Precautionary Settings 是第二道。 |
| **代码对不上**（FMP 的 `BRK-B` 在 IBKR 是 `BRK B`；改名、换代码、多类股） | 建一张 `FMP 代码 → conId` 的对照表，进 git，人工确认新加入的公司。`qualifyContracts` 返回 0 个或多个合约时直接报错。 |
| **订单清单和下到 IBKR 的不一致** | 下单前打印订单清单和金额汇总，需要人输入确认；下单后用 IBKR 的成交回报写账本，和 `orders/<日期>.csv` 逐行对账。 |

### 4.2 运行

| 风险 | 说明和对策 |
|---|---|
| **每周必须人工认证一次** | Gateway 的 Auto restart 每天重启不用重新登录，但 IBKR 每周日 1:00 ET 会让令牌失效，之后第一次登录必须在手机上确认（IBKR 的 API 文档里另有一处写的是周一 **[待验证]**）。IBKR 也可能因为安全原因随时让令牌失效。**月度调仓日手动登录就没有这个问题。** |
| **IBC 已经停止维护** | IBC（自动输入密码、处理弹窗、自动重启）2026-09-01 退役，仓库只读，最后一个版本 3.24.2。社区有几个分支（XYUU/IBC、IBC2.0、ibg-controller、几个 Docker 镜像），都没有原作者背书。**不要依赖它**；IBKR 自带的 Auto restart 已经覆盖了主要需求。 |
| 连接中断 | 错误码 1100 表示和 IBKR 断开，1101 表示恢复但订阅丢了（要重新订阅），1102 表示恢复且数据还在；2104 / 2106 / 2158 只是"行情服务器正常"的提示。每天自动重启时 API 连接一定会断，程序要能重连，或者干脆不跨过重启时间运行。 |
| 限速 | 每秒 50 条消息，超了报错 100，Gateway 可能直接断开。我们每月一百多笔订单，加个节流就够了。 |
| 机器 | 断电、断网、睡眠、系统更新重启。月度手动运行时风险很小；以后要无人值守，再考虑放到一台常开的 Mac mini 上。 |
| 版本升级 | IBKR 会强制淘汰旧版 Gateway；`ib_async` 跟着 Gateway 走。锁定 `ib_async` 的版本，每次升级先在模拟盘上跑一遍。 |

### 4.3 模拟盘和实盘不一样

- 模拟盘的成交是 IBKR 自己的模拟器撮合的，只看最优报价，没有深度；止损单和复杂订单都是模拟的。IBKR 自己说成交价"可能不在当时的市场范围内"。
- 部分订单类型模拟盘不支持（VWAP、竞价单、RFQ、Pegged to Market）。**MOC 在模拟盘上能不能下、成交价是不是收盘价，要实测** **[待验证]**。如果模拟盘不支持，模拟盘阶段改用收盘前几分钟的市价单或限价单，记录和收盘价的差距。
- 所以模拟盘只用来检验"流程对不对"（连得上、订单对、账本对、没重复），**不用来估计成交成本**。成本要看实盘的小资金阶段。

### 4.4 账户和合规

- 只做多、不用杠杆：下单前用 `whatIfOrder` 看保证金变化；账户最好设成现金账户或者在代码里禁止卖空（卖出数量不能超过持仓）。
- 碎股：IBKR 网页和 TWS 支持美股碎股，但 API 下碎股的支持情况和要求没查到官方说明 **[待验证]**。我们的账本本来就按整数股下单，先不用碎股。
- 密码不进仓库，也不进 `.env`：Gateway 每次手动登录；以后要自动登录，再考虑 macOS 钥匙串。
- 行情身份保持 non-professional；个人账户自己写程序下单是允许的。

## 5. 和 qf 怎么接

`IbkrBroker` 和现有的 `OrderListBroker` 用同一个接口：输入是 `qf paper run` 生成的订单（股数），输出是成交记录。具体设计等真正开工时再定，先记下几个原则：

1. **三种模式**：`dry_run`（只连接、核对账户和合约、跑 `whatIfOrder`，不下单）→ `paper`（只接受 `DU` 账户）→ `live`（只接受配置里的实盘账户号，而且要人工确认）。
2. **时点**：决策日收盘后跑 `qf paper run`（和现在一样）；下一个交易日 15:50 ET 之前提交 MOC 单。这一步需要 Allen 在那个时间段开着 Gateway。
3. **账本**：模拟盘阶段，`PaperBroker`（按收盘价记账）和 IBKR 模拟盘并行跑，`qf paper check`（#26）同时对比两者。
4. **股数**：`live/` 已经按价格换成整数股数；IBKR 这边用账户实际的净值和现金重新算一遍，差别太大（比如超过 2%）就停下来。

## 6. 分阶段计划

| 阶段 | 内容 | 前提 | 验收 |
|---|---|---|---|
| **R0 只读** | 装 Gateway、开模拟盘账户、`ib_async` 连上、读账户和持仓、为当前 141 只建 `conId` 对照表 | 无 | 141 只全部唯一匹配；Read-Only API 保持勾选 |
| **R1 模拟盘下单** | 实现 `IbkrBroker`（dry_run + paper），对一个月的订单清单下 MOC 单 | R0 | 成交和订单清单逐行对上；重跑不会重复下单；断线测试通过 |
| **R2 并行** | 每月和 `PaperBroker` 并行跑，至少 2–3 期 | R1、#26 | 每期的持仓和账本一致，差异都能解释 |
| **R3 小资金实盘** | 取消 Read-Only，`live` 模式，金额从小开始 | #35 的决定是"上"、R2 | 实际成交价和收盘价的差距、佣金都记进账本 |

R0 / R1 可以在 #35 之前做，不涉及真钱。R3 一定在 #35 之后。

## 7. 要 Allen 定的事

1. 模拟盘账户是否已经开了？股票行情是否已经订阅（期权包里有没有）？
2. 是否加一个专门给 API 用的用户名（避免和手机 App 抢行情会话）？
3. Gateway 跑在哪台机器：日常用的 MacBook（调仓日手动开）还是一台常开的 Mac mini？
4. 实盘账户是现金账户还是保证金账户？

## 参考

- IBKR：[TWS API 限速](https://www.interactivebrokers.com/docs/tws-api/doc/pacing-limitations/introduction)、[错误码](https://www.interactivebrokers.com/docs/tws-api/ref/error-codes)、[每日 / 每周重新认证](https://www.interactivebrokers.com/docs/tws-api/doc/tws-settings/daily-weekly-reauthentication)、[Auto Restart 注意事项](https://www.ibkrguides.com/traderworkstation/auto-restart-considerations.htm)、[为 API 配置 TWS](https://www.interactivebrokers.eu/campus/trading-lessons/installing-configuring-tws-for-the-api/)、[模拟盘成交和实际市场不一致](https://ibkb.interactivebrokers.com/article/252)、[Web API 限速](https://www.interactivebrokers.com/docs/web-api/trading/usage-and-availability/pacing-limitations)、[API 方案对比](https://www.interactivebrokers.com/en/trading/ib-api.php)、[IB Gateway Stable 下载](https://www.interactivebrokers.com/en/trading/ibgateway-stable.php)
- `ib_async`：[GitHub](https://github.com/ib-api-reloaded/ib_async)、[PyPI](https://pypi.org/project/ib_async/)
- IBC：[仓库（已归档）](https://github.com/IbcAlpha/IBC)、[退役讨论 #347](https://github.com/IbcAlpha/IBC/discussions/347)
