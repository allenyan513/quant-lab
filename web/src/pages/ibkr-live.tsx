import { PageHead } from "@/components/page";
import { Panel, PanelHead, Pill, Td, Th } from "@/design/ui";

/** IBKR 实盘: not open. The ladder a strategy climbs to get here, and what
 *  opening it will take (the decision is #35's, not this page's). */
export function IbkrLive() {
  return (
    <>
      <PageHead title="IBKR 实盘" sub="真实账户，真钱。还没开通：要不要上、什么时候上，见 #35" />
      <Panel flush>
        <PanelHead title="一个策略从研究走到真钱" note="每一级的执行都比上一级更真实；同一个策略文件、同一套下单代码" />
        <table>
          <thead>
            <tr>
              <Th>级别</Th>
              <Th>在哪里执行</Th>
              <Th>回答什么问题</Th>
              <Th>状态</Th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <Td>回测</Td>
              <Td>历史数据</Td>
              <Td>规则在过去有没有用</Td>
              <Td>
                <Pill tone="up">有</Pill>
              </Td>
            </tr>
            <tr>
              <Td>影子账本</Td>
              <Td>本地记账，不碰券商</Td>
              <Td>在没见过的新数据上还灵不灵，和回测对不对得上</Td>
              <Td>
                <Pill tone="up">有</Pill>
              </Td>
            </tr>
            <tr>
              <Td>IBKR 模拟盘</Td>
              <Td>IBKR 模拟账户（DU 开头）</Td>
              <Td>下单链路每天能不能跑通，真实成交和理论差多少</Td>
              <Td>
                <Pill tone="up">有</Pill>
              </Td>
            </tr>
            <tr>
              <Td>IBKR 实盘</Td>
              <Td>IBKR 真实账户（U 开头）</Td>
              <Td>真钱下还是不是这样</Td>
              <Td>
                <Pill>未开通</Pill>
              </Td>
            </tr>
          </tbody>
        </table>
      </Panel>
      <Panel>
        <PanelHead title="开通前要有的" as="h3" />
        <div className="lab-prose">
          <ul>
            <li>单独的入口和命令：账户号写死在配置里，连上的账户必须一模一样，不能靠端口判断。</li>
            <li>升级条件写死：在 IBKR 模拟盘上连续若干个交易日没出错，真实成交和影子账本的差在约定范围以内。</li>
            <li>更严的上限：本金小、单笔小、每天最大亏损，触发就停；页面上有"全部停止"。</li>
            <li>先半自动：每天由人批准，稳定一段时间以后再考虑定时自动。</li>
          </ul>
          <p>
            判断标准在{" "}
            <a className="c-accent" href="https://github.com/allenyan513/quant-lab/issues/35" target="_blank" rel="noreferrer">
              #35
            </a>{" "}
            里定。
          </p>
        </div>
      </Panel>
    </>
  );
}
