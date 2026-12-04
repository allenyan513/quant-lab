"""Independent saved-artifact accounting and protocol checks for development 002."""
from pathlib import Path
import hashlib
import json

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / 'data/runs/turnover_development_002'


def verify():
    report=json.loads((RUN/'comparison.json').read_text())
    assert len(report['results'])==48
    assert report['validation_updates']==0 and not report['intended_recent_year_evaluated']
    assert json.loads((RUN/'config.json').read_text())==report['configuration']
    assert (RUN/'protocol.md').read_bytes()==(ROOT/'research/04_news_rl/TURNOVER_PROTOCOL.md').read_bytes()
    for name,digest in report['code']['source_sha256'].items():
        current = ROOT/name
        snapshot = RUN/'source_snapshot'/name
        source = current if hashlib.sha256(current.read_bytes()).hexdigest()==digest else snapshot
        assert hashlib.sha256(source.read_bytes()).hexdigest()==digest, name
    seen=set()
    control_counts={}
    for row in report['results']:
        key=(row['strategy'],row['bps_each'])
        assert key not in seen
        seen.add(key)
        folder=RUN/row['artifact_directory']
        equity=pd.read_csv(folder/'equity.csv')
        trades=pd.read_csv(folder/'trades.csv')
        actions=json.loads((folder/'actions.json').read_text())
        assert len(actions)==len(equity)==188
        assert (equity.cash >= -1e-7).all()
        assert abs(equity.holdings.iloc[-1]) < 1e-7
        assert abs(equity.equity.iloc[-1]/100000-1-row['net_return'])<1e-12
        assert len(trades)==row['fills']
        assert abs(trades.fee.sum()-row['commissions'])<1e-7
        assert f"{row['net_return']*100:.2f}%"==row['statistics']['Total Return']
        assert actions[-1]['forced_exit'] and not any(actions[-1]['targets'])
        if row['mode']=='controlled':
            permitted=set()
            for index,action in enumerate(actions):
                reason=action['control_reason']
                control_counts[reason]=control_counts.get(reason,0)+1
                if index != len(actions)-1:
                    assert action['decision_due']==(index%5==0)
                    if index%5:
                        assert action['targets'] is None and reason=='schedule'
                if reason in ['rebalance','forced_exit']:
                    permitted.add(action['date'][:10])
            assert set(trades.day).issubset(permitted)
    # The baseline extension must preserve the original seed-42 learning and execution.
    for profile in ['market_only','market_plus_news']:
        old=ROOT/'data/runs/trading_development_001_verified'/f'rl_{profile}'
        new=RUN/'cost_5'/f'rl_daily_{profile}_seed42'
        assert (old/'statistics.json').read_bytes()==(new/'statistics.json').read_bytes()
        a=json.loads((old/'policy.json').read_text())
        b=json.loads((RUN/'policies'/f'daily_{profile}_seed42'/'policy.json').read_text())
        assert a['agent']==b['agent'] and a['scaler']==b['scaler']
    for aggregate in report['aggregates']:
        rows=[r for r in report['results'] if r['mode']==aggregate['mode'] and
              r['profile']==aggregate['profile'] and r['bps_each']==aggregate['bps_each']]
        assert len(rows)==3
        assert abs(np.mean([r['net_return'] for r in rows])-aggregate['mean_return'])<1e-12
    result={'status':'passed','portfolio_evaluations_checked':48,'equity_rows_each':188,
            'daily_seed42_reproduces_original_policies_and_statistics':True,
            'protocol_and_source_hashes_verified':True,'controlled_action_counts':control_counts}
    (RUN/'verification.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))
    return result


if __name__=='__main__':
    verify()
