"""Independent accounting, cutoff and selection audit for development trial 003."""
from pathlib import Path
import hashlib
import json
import math
import sys
from datetime import datetime

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from quantlab.research.inner_validation import CANDIDATES, FOLDS, Ensemble
from quantlab.research.policy_gradient import Scaler
from quantlab.research.public_stocknet import PUBLIC_FEATURES, build
from quantlab.research.news_signal import NEWS_FEATURES
from quantlab.research.trading_env import Costs, load_market
from quantlab.research.turnover_experiment import TurnoverEnv

RUN = ROOT/'data/runs/inner_validation_development_003'


def verify():
    x=json.loads((RUN/'comparison.json').read_text())
    metadata=json.loads((RUN/'run.json').read_text())
    selection=json.loads((RUN/'selection.json').read_text())
    assert metadata['status']=='completed' and len(x['results'])==24
    assert not x['intended_recent_year_evaluated'] and x['validation_updates']==0
    assert json.loads((RUN/'config.json').read_text())==x['configuration']
    assert selection==x['selection']
    assert hashlib.sha256((RUN/'selection.json').read_bytes()).hexdigest()==x['selection_sha256']
    assert hashlib.sha256((RUN/'inner_results.json').read_bytes()).hexdigest()==selection['inner_results_sha256']
    assert (RUN/'protocol.md').read_bytes()==(ROOT/'research/04_news_rl/INNER_VALIDATION_PROTOCOL.md').read_bytes()
    for name,digest in x['code']['source_sha256'].items():
        assert hashlib.sha256((RUN/'source_snapshot'/name).read_bytes()).hexdigest()==digest
    panel,source=build(ROOT/'data/mine/public_stocknet_v1')
    market=load_market(ROOT/'data/mine/public_stocknet_v1',panel)
    profiles={'market_only':PUBLIC_FEATURES,'market_plus_news':(*PUBLIC_FEATURES,*NEWS_FEATURES)}
    for filename,digest in x['inner_policy_sha256'].items():
        path=RUN/filename
        assert hashlib.sha256(path.read_bytes()).hexdigest()==digest
        a=json.loads(path.read_text());fold=a['fold']
        rows=panel[(panel.date>=pd.Timestamp(fold['training_first'])) & (panel.date<=pd.Timestamp(fold['training_last']))]
        expected=Scaler.fit(rows,profiles[a['profile']]).to_dict()
        assert a['scaler']==expected
        history=pd.read_csv(path.parent/'training.csv')
        assert len(history)==40 and (history['last']<=fold['training_last']).all()
        assert (history['first']>=fold['training_first']).all()
        assert (history['last']<fold['evaluation_first']).all()
    assert len(x['inner_policy_sha256'])==12
    for filename,digest in x['reused_full_year_policy_sha256'].items():
        assert hashlib.sha256((RUN/filename).read_bytes()).hexdigest()==digest
    seen=set()
    for row in x['results']:
        key=(row['phase'],row['fold'],row['strategy'],row['seed'])
        assert key not in seen;seen.add(key)
        folder=RUN/row['artifact_directory']
        equity=pd.read_csv(folder/'equity.csv');trades=pd.read_csv(folder/'trades.csv')
        actions=json.loads((folder/'actions.json').read_text())
        assert len(equity)==len(actions)
        assert equity.day.iloc[0]==row['first'] and equity.day.iloc[-1]==row['last']
        assert (equity.cash>=-1e-7).all() and abs(equity.holdings.iloc[-1])<1e-7
        assert abs(equity.equity.iloc[-1]/100000-1-row['net_return'])<1e-12
        assert f"{row['net_return']*100:.2f}%"==row['statistics']['Total Return']
        assert len(trades)==row['fills'] and abs(trades.fee.sum()-row['commissions'])<1e-7
        assert actions[-1]['forced_exit'] and not any(actions[-1]['targets'])
        if row['phase']=='inner':
            fold=next(f for f in FOLDS if f['fold']==row['fold'])
            assert row['first']==fold['evaluation_first'] and row['last']==fold['evaluation_last']
        else:
            assert (folder/'equity.csv').stat().st_mtime >= datetime.fromisoformat(selection['locked_at']).timestamp()
        permitted=set()
        for index,action in enumerate(actions):
            if index!=len(actions)-1 and index%5:
                assert action['targets'] is None and action['control_reason']=='schedule'
            if action['control_reason'] in ('rebalance','forced_exit'):
                permitted.add(action['date'][:10])
        assert set(trades.day).issubset(permitted)
    # Recompute selection from saved portfolio outcomes, without the selection function.
    inner=json.loads((RUN/'inner_results.json').read_text())
    assert inner==[r for r in x['results'] if r['phase']=='inner' and r['seed'] is None]
    scores=[]
    for name in CANDIDATES:
        values=[next(r['net_return'] for r in inner if r['strategy']==name and r['fold']==f['fold']) for f in FOLDS]
        score=sum(math.log1p(value) for value in values)
        eligible=name=='cash' or all(value>0 for value in values)
        expected=next(s for s in selection['scores'] if s['candidate']==name)
        assert expected['eligible']==eligible and abs(expected['sum_log_return']-score)<1e-12
        scores.append((name,score,eligible))
    winner=max((r for r in scores if r[2]),key=lambda r:(r[1],-CANDIDATES.index(r[0])))[0]
    assert selection['selected']==winner and selection['used_2015'] is False
    assert x['selected_replay']==next(r for r in x['results'] if r['phase']=='replay' and r['strategy']==winner)
    # Replay all six ensemble accounts from saved weights without any fitting.
    checked=0
    for row in x['results']:
        if row['seed'] is not None or not row['strategy'].startswith('rl_'):
            continue
        profile=row['strategy'][3:]
        if row['phase']=='inner':
            artifacts=[json.loads((RUN/'policies'/row['fold']/f'{profile}_seed{seed}'/'policy.json').read_text()) for seed in [42,43,44]]
        else:
            artifacts=[json.loads((RUN/'full_2014_reused'/f'controlled_{profile}_seed{seed}'/'policy.json').read_text()) for seed in [42,43,44]]
        model=Ensemble(artifacts)
        env=TurnoverEnv(market,profiles[profile],row['first'],row['last'],costs=Costs(5,5),transform=model.scaler.transform)
        observation=env.observation()
        while not env.done:
            targets=model.action(observation) if env.decision_due else None
            observation,_,_,_=env.step(targets)
        expected=pd.read_csv(RUN/row['artifact_directory']/'equity.csv').equity.to_numpy()
        actual=np.asarray([day.equity for day in env.broker.days])
        np.testing.assert_allclose(actual,expected,rtol=0,atol=1e-8)
        checked+=1
    result={'status':'passed','portfolio_evaluations_checked':24,'new_policy_cutoffs_checked':12,
            'ensemble_equity_paths_reproduced':checked,'selection_recomputed_independently':True,
            'selection_locked_before_replay':True,'no_recent_year_evaluation':True}
    (RUN/'verification.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))
    return result


if __name__=='__main__':
    verify()
