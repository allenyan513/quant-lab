"""Build the cumulative PDF, including completed inner-validation trial 003 when available.

Requires reportlab, numpy and pandas. Usage from repo root:
python research/04_news_rl/build_report.py --output /absolute/path/Quant_Lab_Results.pdf
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, Flowable

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / 'data/runs/turnover_development_002'
OLD = ROOT / 'research/04_news_rl/out/trading_development_001.json'
PRED = ROOT / 'research/04_news_rl/out/stocknet_development_001.json'
NAVY = colors.HexColor('#15304A')
TEAL = colors.HexColor('#067C83')
RED = colors.HexColor('#AD3E49')
GRAY = colors.HexColor('#526477')
LIGHT = colors.HexColor('#EEF4F7')
WIDTH = 499


def percent(value):
    return f'{100*value:+.2f}%'


class EquityChart(Flowable):
    def __init__(self, lines, height=170):
        super().__init__()
        self.width, self.height, self.lines = WIDTH, height, lines

    def draw(self):
        c = self.canv
        palette = [NAVY, TEAL, RED, colors.HexColor('#B18521')]
        x0, y0, w, h = 42, 34, WIDTH-54, self.height-48
        all_values = np.concatenate([np.r_[100, values] for _, values in self.lines])
        low, high = np.floor(all_values.min()/5)*5-1, np.ceil(all_values.max()/5)*5+1
        for tick in np.linspace(low, high, 5):
            y = y0 + (tick-low)/(high-low)*h
            c.setStrokeColor(colors.HexColor('#DFE6EB')); c.line(x0, y, x0+w, y)
            c.setFillColor(GRAY); c.setFont('Arial', 8); c.drawRightString(x0-6, y-3, f'{tick:.0f}')
        for idx, (label, values) in enumerate(self.lines):
            values = np.r_[100, values]
            path = c.beginPath()
            for j, value in enumerate(values):
                x, y = x0 + j/(len(values)-1)*w, y0+(value-low)/(high-low)*h
                if j == 0: path.moveTo(x,y)
                else: path.lineTo(x,y)
            c.setStrokeColor(palette[idx]); c.setLineWidth(1.4); c.drawPath(path)
            c.setFillColor(palette[idx]); c.setFont('Arial', 8)
            c.drawString(x0+(idx%2)*225, 14-(idx//2)*11, label)
        c.setFont('Arial', 8); c.setFillColor(GRAY)
        c.drawString(x0, y0-12, 'Jan 2015'); c.drawRightString(x0+w, y0-12, 'Sep 2015')


def build(destination):
    new = json.loads((RUN/'comparison.json').read_text())
    latest_run = ROOT/'data/runs/inner_validation_development_003'
    latest = None
    if (latest_run/'comparison.json').exists():
        latest = json.loads((latest_run/'comparison.json').read_text())
        assert json.loads((latest_run/'run.json').read_text())['status'] == 'completed'
        assert json.loads((latest_run/'verification.json').read_text())['status'] == 'passed'
    old = json.loads(OLD.read_text())
    pred = json.loads(PRED.read_text())
    status = json.loads((RUN/'run.json').read_text())
    verification = json.loads((RUN/'verification.json').read_text())
    assert status['status'] == 'completed' and len(new['results']) == 48
    assert verification['status'] == 'passed'
    assert new['intended_recent_year_evaluated'] is False and new['validation_updates'] == 0
    fontroot = Path('/System/Library/Fonts/Supplemental')
    for name, file in [('Arial','Arial.ttf'),('Arial-Bold','Arial Bold.ttf'),('Arial-Italic','Arial Italic.ttf')]:
        pdfmetrics.registerFont(TTFont(name, str(fontroot/file)))
    pdfmetrics.registerFontFamily('Arial',normal='Arial',bold='Arial-Bold',italic='Arial-Italic',boldItalic='Arial-Bold')
    styles = getSampleStyleSheet()
    for key in ['Normal','BodyText']:
        styles[key].fontName='Arial'; styles[key].fontSize=10; styles[key].leading=14
    styles.add(ParagraphStyle('Title2',fontName='Arial-Bold',fontSize=26,leading=30,textColor=NAVY,spaceAfter=16))
    styles.add(ParagraphStyle('Section',fontName='Arial-Bold',fontSize=17,leading=21,textColor=NAVY,spaceAfter=12))
    styles.add(ParagraphStyle('Sub',fontName='Arial-Bold',fontSize=11,leading=15,textColor=TEAL,spaceBefore=10,spaceAfter=5))
    styles.add(ParagraphStyle('Small2',fontName='Arial',fontSize=8.5,leading=11,textColor=GRAY,spaceAfter=7))
    styles.add(ParagraphStyle('Cell',fontName='Arial',fontSize=8.4,leading=11))
    styles.add(ParagraphStyle('Head',fontName='Arial-Bold',fontSize=8.4,leading=11,textColor=colors.white))
    styles.add(ParagraphStyle('Compact',fontName='Arial',fontSize=9.5,leading=12.5))
    story=[]
    compact=False
    def p(text,style='BodyText'):
        selected='Compact' if compact and style=='BodyText' else style
        story.append(Paragraph(text,styles[selected])); story.append(Spacer(1,3 if compact else 6))
    def title(text): p(text,'Section')
    def sub(text): p(text,'Sub')
    def table(headers,rows,widths=None):
        cells=[[Paragraph(escape(str(x)),styles['Head']) for x in headers]]
        cells += [[Paragraph(escape(str(x)),styles['Cell']) for x in row] for row in rows]
        t=Table(cells,colWidths=widths,repeatRows=1,hAlign='LEFT')
        t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),NAVY),('VALIGN',(0,0),(-1,-1),'TOP'),
            ('LEFTPADDING',(0,0),(-1,-1),7),('RIGHTPADDING',(0,0),(-1,-1),7),
            ('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6),
            ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,LIGHT]),
            ('LINEBELOW',(0,-1),(-1,-1),.5,colors.HexColor('#D4DEE5'))]))
        story.append(t); story.append(Spacer(1,10))
    def page(): story.append(PageBreak())
    aggregates = new['aggregates']
    def agg(mode,profile,bps=5):
        return next(r for r in aggregates if r['mode']==mode and r['profile']==profile and r['bps_each']==bps)
    def label(profile): return 'Price only' if profile=='market_only' else 'Price + text'
    base=[r for r in new['results'] if r['bps_each']==5]
    def number(stats,key): return stats.get(key,'—')

    p('QUANT LAB / DEVELOPMENT REPORT','Small2')
    p('Short-term trading<br/>with text and reinforcement learning','Title2')
    p('Cumulative results through 4 December 2026. Prepared for Noah Crouse and the project group.','Small2')
    candidate_labels = {'cash':'Cash', 'buy_hold':'Buy-and-hold', 'rl_market_only':'Controlled price RL',
                        'rl_market_plus_news':'Controlled price + text RL'}
    if latest:
        selected_name = candidate_labels[latest['selection']['selected']]
        p('<b>Current finding:</b> we now select a candidate using two chronological checks inside 2014, before a locked replay of 2015. This strengthens the evaluation procedure; it does not establish a reliable profitable strategy or undo earlier inspection of 2015.')
        sub('Latest experiment: training-period validation')
        rows=[]
        for score in latest['selection']['scores']:
            rows.append([candidate_labels[score['candidate']],percent(score['quarter_returns'][0]),
                         percent(score['quarter_returns'][1]),'Yes' if score['eligible'] else 'No'])
        table(['Candidate','Jul–Sep 2014','Oct–Dec 2014','Eligible'],rows,[190,110,110,89])
        p(f'<b>Locked selection: {selected_name}.</b> An invested candidate must be positive in both quarters to qualify. The eligible candidate with the best compounded return wins; otherwise cash is selected. No best seed is chosen.')
        replay=latest['selected_replay']
        p(f"The selected single-account strategy returned <b>{percent(replay['net_return'])}</b> in the January–September 2015 development replay. This is not a fresh holdout or a recent-market result.",'Small2')
        sub('What is complete')
        p('Price/text forecasts, costed trading, initial RL agents, turnover/cost/seed checks, and now 12 additional bounded-training policies with 24 portfolio evaluations. Earlier trial results remain included in this report.')
    else:
        p('<b>Current finding:</b> the prototype works as a research pipeline, but these experiments have not established a reliable profitable trading strategy. The first RL agents underperformed simple rules.')
        sub('Turnover follow-up at the original cost scenario')
        rows=[]
        for profile in ['market_only','market_plus_news']:
            d,c=agg('daily',profile),agg('controlled',profile)
            rows.append([label(profile),percent(d['mean_return']),percent(c['mean_return']),
                         f"{d['mean_fills']:.0f} → {c['mean_fills']:.0f}"])
        table(['RL inputs','Daily: mean return','Controlled: mean return','Mean fills'],rows,[115,125,135,124])
        p('Means cover seeds 42, 43 and 44; costs are 5 bps commission plus 5 bps slippage each side. Only 3 of 6 paired seed/input comparisons improve.','Small2')
        sub('What is complete')
        p('A data/text pipeline, forecasts, costed portfolio simulation, initial RL agents and a turnover follow-up with 12 policies and 48 portfolio evaluations.')
    sub('What these results do not establish')
    p('The data covers four selected stocks in 2014–2015. Text features count words and keywords; they do not understand event context or prove why a price moved. No current-market performance or statistical significance is claimed.')
    p('<b>The intended December 2025–November 2026 final test remains untouched and is absent from this dataset. No live or paper trading has occurred.</b>')
    p('Project status: local, uncommitted work on feature/news-price-baseline. Nothing from this work has been pushed to the shared GitHub repository.','Small2')
    page()

    title('1 / Data, timing and prediction results')
    table(['Item','Actual experiment'],[
        ['Source','StockNet public archive; 2,094 hash-verified files'],
        ['Companies','AAPL, MSFT, JPM, XOM'],
        ['Text / market data','18,349 deduplicated social posts; 1,760 stock-session observations'],
        ['Training / evaluation','2014 / January–September 2015'],
        ['Text availability','Creation time + assumed 24-hour delay, then a conservative session gate'],
        ['Market inputs','Prior-session 1/5-day returns, 20-day volatility and 14-day RSI'],
        ['Text inputs','32 hashed word features, post counts and fixed event-keyword counts'],
    ],[115,384])
    p('The archive does not provide historical first-received timestamps. The assumed delay is explicitly marked as exploratory; no historical first-seen field is invented. Social posts are not a curated company-news corpus.','Small2')
    sub('Price-only versus price-plus-text forecasts')
    rows=[]
    rank=[]
    for horizon,block in pred['report']['horizons'].items():
        a=block['models']['market_only']['validation'];b=block['models']['market_plus_news']['validation']
        rows.append([horizon,f"{a['direction_accuracy']*100:.2f}%",f"{b['direction_accuracy']*100:.2f}%",
                     f"{a['mae']*100:.3f}",f"{b['mae']*100:.3f}"])
        rank.append([horizon,str(a['rows']),str(a['sessions']),f"{a['daily_rank_ic']:.4f}",f"{b['daily_rank_ic']:.4f}"])
    table(['Sessions','Price direction','+ Text direction','Price MAE','+ Text MAE'],rows,[65,110,115,105,104])
    p('Direction accuracy is the share of correctly predicted up/down outcomes. MAE is average absolute return error in percentage points; lower is better. Labels are adjusted open-to-open returns, not portfolio returns.','Small2')
    table(['Sessions','Eval. rows','Eval. days','Price rank IC','+ Text rank IC'],rank,[65,90,90,125,129])
    p('Rank IC measures agreement between predicted and realized daily stock rankings. Only four stocks are ranked, so it is a noisy diagnostic. Text coverage is 87.0% of training rows and 92.7% of evaluation rows.','Small2')
    p('<b>Finding:</b> text modestly improves direction at three and five sessions, but worsens prediction magnitude error at all three horizons. No dependable trading edge follows from these diagnostics.')
    page()

    title('2 / First costed trading and RL trial')
    p('All strategies start with $100,000. The same broker executes at the open, charges costs, marks positions at the close, and liquidates at the final open. Cash earns zero interest.')
    names={'cash':'Cash','equal_weight_buy_hold':'Buy-and-hold','rule_market_only':'Price rule',
           'rule_market_plus_news':'Price + text rule','rl_market_only':'Price RL','rl_market_plus_news':'Price + text RL'}
    rows=[]
    for key,stats in old['strategies'].items():
        rows.append([names[key],stats['Total Return'],stats['Max Drawdown'],stats['Fills'],stats['Fees']])
    table(['Strategy','Net return','Max drawdown','Fills','Commissions'],rows,[145,80,100,65,109])
    lines=[]
    for key in ['equal_weight_buy_hold','rule_market_plus_news','rl_market_only','rl_market_plus_news']:
        frame=pd.read_csv(ROOT/'data/runs/trading_development_001_verified'/key/'equity.csv')
        lines.append((names[key],frame.equity.to_numpy()/1000))
    story.append(EquityChart(lines,185)); story.append(Spacer(1,10))
    p('Chart: portfolio value indexed to 100 at inception. Net returns include 5 bps commission and 5 bps slippage each side. Commission totals exclude the slippage already embedded in execution prices.','Small2')
    sub('How the strategies work')
    p('Buy-and-hold targets 22.5% in each stock with 10% cash. Prediction rules rebalance every three sessions, buying up to two stocks whose frozen three-session forecasts exceed +0.2%, at 45% each. RL selects among 13 predefined cash/hold/stock-allocation actions.')
    p('The small policy-gradient network has 16 hidden units. Each agent trained for 40 random windows of 60 sessions using only 2014 data (2,400 daily steps), with seed 42. This is an initial policy-gradient learner, not PPO.')
    p('<b>Finding:</b> the text rule lost less than buy-and-hold but still underperformed cash. RL traded heavily and performed worse. Costs are a concern, but this trial did not isolate costs as the cause of all losses.')
    page()

    title('3 / New trial: turnover controls and costs')
    p('The written protocol was saved before this follow-up ran. The comparison keeps the original data, architecture, 40 × 60-session training budget and portfolio limits. Both input sets are trained under daily and controlled trading, using seeds 42, 43 and 44.')
    table(['Control','Implementation'],[
        ['Five-session schedule','Allocation proposals only at positions 0, 5, 10, …; keep shares in between.'],
        ['10-point deadband','On a decision day, keep shares if every proposed weight change is below 10 percentage points, using prior-close weights.'],
        ['Same training/evaluation rules','Controlled policies learn with the controls active. Final liquidation overrides all controls.'],
        ['Frozen cost sensitivity','Train at 5+5 bps; evaluate the same frozen policies at 0+0, 5+5 and 10+10 bps per side.'],
    ],[135,364])
    rows=[]
    for mode in ['daily','controlled']:
        for profile in ['market_only','market_plus_news']:
            a=agg(mode,profile)
            rows.append([f'{mode.title()} / {label(profile)}',percent(a['mean_return']),
                         f"{percent(a['min_return'])} to {percent(a['max_return'])}",
                         f"{a['mean_fills']:.0f}",f"${a['mean_commissions']:,.0f}"])
    table(['Policy group','Mean return','Seed range','Mean fills','Mean fees'],rows,[137,83,130,65,84])
    sub('Mean returns when execution costs change')
    rows=[]
    for mode in ['daily','controlled']:
        for profile in ['market_only','market_plus_news']:
            rows.append([f'{mode.title()} / {label(profile)}']+[percent(agg(mode,profile,b)['mean_return']) for b in [0,5,10]])
    table(['Policy group','0 + 0 bps','5 + 5 bps','10 + 10 bps'],rows,[190,103,103,103])
    p('A basis point (bp) is 0.01%. Columns show commission + slippage on each side. These are scenarios, not calibrated live-broker estimates. Costs change cash/holdings and can change later actions, so the differences are not a pure same-trades cost attribution.','Small2')
    p('<b>Finding:</b> controls reduce mean fills by about 72% for price-only RL and 81% for price-plus-text RL. Mean returns at the original costs improve, but only 3 of 6 paired comparisons improve, and every group still has a negative mean return even with zero execution costs. Costs are therefore not the only obstacle.')
    p('Controlled agents receive fewer policy decisions within the same daily-step budget. Any performance change reflects the whole constrained setup, rather than an isolated causal effect of turnover. Three seeds provide an initial stability check, not a confidence interval.','Small2')
    page()

    title('4 / Every RL seed and cost scenario')
    p('All results are retained; no winning seed or policy is selected. Values below are net returns. The last two columns describe the original 5+5 bps scenario.')
    rows=[]
    for mode in ['daily','controlled']:
        for profile in ['market_only','market_plus_news']:
            for seed in [42,43,44]:
                matches=[r for r in new['results'] if r['mode']==mode and r['profile']==profile and r['seed']==seed]
                mid=next(r for r in matches if r['bps_each']==5)
                rows.append([f'{mode.title()} / {label(profile)}',str(seed)]+
                    [percent(next(r for r in matches if r['bps_each']==b)['net_return']) for b in [0,5,10]]+
                    [str(mid['fills']),mid['statistics']['Max Drawdown']])
    table(['Group','Seed','0+0','5+5','10+10','Fills*','Drawdown*'],rows,[142,38,64,64,64,47,80])
    sub('Reference strategies across costs')
    rows=[]
    for name in ['cash','buy_hold','rule_market_only','rule_market_plus_news']:
        records=[r for r in new['results'] if r['strategy']==name]
        labels={'cash':'Cash','buy_hold':'Buy-and-hold','rule_market_only':'Price rule','rule_market_plus_news':'Price + text rule'}
        rows.append([labels[name]]+[percent(next(r for r in records if r['bps_each']==b)['net_return']) for b in [0,5,10]])
    table(['Reference','0 + 0 bps','5 + 5 bps','10 + 10 bps'],rows,[190,103,103,103])
    p('The reference rules are unchanged from trial 001. The frozen supervised models were trained only on 2014; no new forecast fitting occurs during this trial. Daily seed 42 is also checked against the saved original trial.','Small2')
    p('Drawdown is the largest peak-to-trough loss; fills count executed stock orders, not decision days. A portfolio change can generate several fills. Scenario-specific trades, equity curves, actions and statistics are saved for all 48 evaluations.','Small2')
    page()

    if latest:
        title('5 / New: validation within the training year')
        p('Earlier choices were assessed repeatedly against the same 2015 period. Trial 003 adds a fixed inner selection procedure that uses only 2014 outcomes. The 2015 replay starts after the selection record is saved.')
        table(['Fold','Fit range','Evaluation range'],[
            ['A','Jan–Jun 2014','Jul–Sep 2014'],
            ['B','Jan–Sep 2014','Oct–Dec 2014'],
        ],[60,210,229])
        sub('What changes in the implementation')
        p('Training accepts explicit cutoffs inside 2014. Feature preprocessing and every sampled training window stop at that cutoff. Twelve fresh agents are fitted: two folds × two input sets × three seeds. Each keeps the original 40 × 60-session training budget and the five-session/deadband controls.')
        p('For each RL candidate, the three agents vote through the arithmetic mean of their action probabilities. The highest-probability action is applied to one real simulated account; ties use the lowest action index. This is an executable ensemble, not an average of three portfolio returns.')
        sub('The selection rule, fixed before these results')
        p('Compare cash, buy-and-hold, controlled price RL and controlled price-plus-text RL. Invested candidates must be strictly positive in both inner quarters. Rank eligible candidates by the sum of net log returns across those quarters, equivalent to compounding. Use cash if none qualifies. Ties prefer simpler candidates. No hyperparameter tuning, early stopping or best-seed selection occurs.')
        rows=[]
        for score in latest['selection']['scores']:
            rows.append([candidate_labels[score['candidate']],percent(score['quarter_returns'][0]),
                         percent(score['quarter_returns'][1]),percent(score['compounded_inner_return']),
                         'Yes' if score['eligible'] else 'No'])
        table(['Candidate','Q3 return','Q4 return','Compounded','Eligible'],rows,[160,85,85,90,79])
        p(f"<b>Selected: {candidate_labels[latest['selection']['selected']]}.</b> This decision was written before the subsequent full-2014-policy replay began.")
        p('The positive-quarter hurdle is a predeclared research choice, not a guarantee of future safety or profitability. The two fitting ranges overlap, and the two quarters are too few to establish stability.','Small2')
        page()

        title('6 / New: every inner-validation seed')
        p('These are individual-agent diagnostics; selection uses the ensemble accounts on the preceding page. All accounts include the same 5+5 bps per-side costs and final liquidation.')
        rows=[]
        for fold in ['A','B']:
            for profile in ['market_only','market_plus_news']:
                for seed in [42,43,44]:
                    r=next(r for r in latest['results'] if r['phase']=='inner' and r['fold']==fold and
                           r['strategy']==f'rl_{profile}' and r['seed']==seed)
                    rows.append([fold,label(profile),seed,percent(r['net_return']),
                                 r['statistics']['Max Drawdown'],r['fills'],f"${r['commissions']:,.0f}"])
        table(['Fold','Inputs','Seed','Net return','Drawdown','Fills','Fees'],rows,[45,112,40,80,83,55,84])
        sub('Ensemble versus individual-member average')
        rows=[]
        for fold in ['A','B']:
            for profile in ['market_only','market_plus_news']:
                members=[r for r in latest['results'] if r['phase']=='inner' and r['fold']==fold and
                         r['strategy']==f'rl_{profile}' and r['seed'] is not None]
                ensemble=next(r for r in latest['results'] if r['phase']=='inner' and r['fold']==fold and
                              r['strategy']==f'rl_{profile}' and r['seed'] is None)
                values=[r['net_return'] for r in members]
                rows.append([fold,label(profile),percent(np.mean(values)),
                             f'{percent(min(values))} to {percent(max(values))}',percent(ensemble['net_return'])])
        table(['Fold','Inputs','Member mean','Member range','Ensemble account'],rows,[45,110,100,140,104])
        p('An ensemble account can differ substantially from the member mean because averaging action probabilities changes decisions, allocations and subsequent observations. Neither three seeds nor two quarters gives a statistical confidence interval.','Small2')
        page()

        title('7 / New: locked 2015 development replay')
        p('After selection is locked, the replay reuses the saved full-2014 controlled policies from trial 002 with the same seeds and settings. No identical-model retraining is needed. Both ensembles are shown for transparency; their replay results cannot change the locked selection.')
        rows=[]
        for r in latest['results']:
            if r['phase']=='replay':
                name=candidate_labels[r['strategy']]+(' [selected]' if r['strategy']==latest['selection']['selected'] else '')
                rows.append([name,percent(r['net_return']),r['statistics']['Max Drawdown'],r['fills'],f"${r['commissions']:,.0f}"])
        table(['Single-account strategy','Net return','Drawdown','Fills','Fees'],rows,[190,80,85,55,89])
        lines=[]
        for r in latest['results']:
            if r['phase']=='replay':
                frame=pd.read_csv(latest_run/r['artifact_directory']/'equity.csv')
                lines.append((candidate_labels[r['strategy']],frame.equity.to_numpy()/1000))
        story.append(EquityChart(lines,190)); story.append(Spacer(1,12))
        p('Chart: net equity indexed to 100, including commissions, slippage and final liquidation. A selected cash strategy earns zero interest in this scenario.','Small2')
        sub('What this step establishes')
        p('Model-family selection can now be made from explicit training-period folds, with bounded preprocessing, no best-seed choice and a saved decision before later evaluation. The saved selection, all 24 accounts and all 12 new training cutoffs are audited; all six ensemble equity curves are independently replayed from saved weights.')
        sub('What it cannot establish')
        p('The research direction already reflects earlier 2015 observations. Adding inner validation does not erase that history. These are four stocks, two inner quarters and an already inspected replay period. The intended recent-year final test remains absent and untouched.')
        page()

    title(('8' if latest else '5') + ' / Additional original portfolio metrics')
    p('These metrics accompany the headline table from trial 001. They summarize a nine-month development period; annualized values are extrapolations, not observed full-year returns.')
    rows=[]
    for key,stats in old['strategies'].items():
        rows.append([names[key],stats['Annual Return'],stats['Annual Volatility'],stats['Sharpe Ratio'],stats['Turnover (Annual)'],stats['End Equity']])
    table(['Strategy','Annual return','Annual vol.','Sharpe','Annual turnover','End equity'],rows,[130,75,75,55,85,79])
    sub('Accounting and practical assumptions')
    p('The existing QuantLab broker and portfolio-statistics functions are reused. A research-only execution guard clips unaffordable buys at actual fill prices. Targets are long-only, at most 45% per stock and 90% combined; actual weights can drift after gaps. The broker also applies its existing 0.25% portfolio sizing reserve and rounds toward whole units.')
    p('The StockNet archive lacks a raw corporate-action ledger. The experiment therefore trades dividend-adjusted synthetic share units: dividend returns are embedded in adjusted prices and are not separately paid again. Reported dividend cash is zero. This is a research approximation, not a complete live execution model.')
    p('Decisions use prior-known features and previous-close holdings. Orders fill at the current open, with fees and slippage. Daily reward is log portfolio return including overnight gains/losses on existing positions. The last session liquidates at the open, including exit costs.')
    sub('Why basic text can still help without understanding news')
    p('Word patterns can correlate with later price behavior without representing the event itself. The present features cannot distinguish reliably between a surprise resignation, an expected succession, a rumor and a retrospective explanation. Adding a richer event model is still a research milestone.')
    p('The hypothetical Jensen resignation discussed during planning was an example, not a historical event or a training label. None of these results demonstrate causal attribution of news to price moves.','Small2')
    page()

    compact=bool(latest)
    title(('9' if latest else '6') + ' / Verification, limits and next decisions')
    sub('Verification completed')
    if latest:
        p('<b>61 isolated tests pass:</b> the prior 54 plus seven checks for bounded training/scaling, selection gates, date rejection, default compatibility and ensemble behavior. Independent audits cover all 48 trial-002 and 24 trial-003 accounts; the six new ensemble equity paths reproduce from saved weights.')
    else:
        p('<b>54 isolated tests pass:</b> news/provider, public-data and trading/learning checks, including five turnover-control tests.')
    p('The original experiment reproduced all six strategy-statistics files and both saved policies exactly. In the follow-up, the daily seed-42 agents are checked against those original artifacts. Evaluation uses frozen policies and zero learning updates. Source/configuration hashes and the pre-run protocol are retained.')
    p('The full application lint/pytest suite and actual Store/Parquet integration remain unrun because dependencies are unavailable. Runs are local drafts and are not registered in the shared experiment database.','Small2')
    sub('Limits that still govern interpretation')
    p('Only four retrospectively chosen surviving companies; one old and short market period; archived price adjustments and revisions; assumed social arrival timing; no curated news archive; no semantic event model; and limited RL training. The 2015 evaluation period was already inspected during development and is not a pristine final test.')
    sub('Next development priorities')
    p('1. Extend the new training-period validation to wider data and more market regimes.<br/>2. Expand companies, years and reliable news availability data.<br/>3. Test event/context features against the same price-only baseline.<br/>4. Reassess transaction-cost assumptions and learning stability.<br/>5. Freeze a justified design, then obtain and evaluate the recent-year final test once. Consider forward paper trading only after that evidence.')
    sub('Where the evidence lives')
    table(['Record','Repository-relative location'],[
        ['Working plan','research/04_news_rl/README.md'],
        ['Prediction / first trading results','research/04_news_rl/out/stocknet_development_001.json; trading_development_001.json'],
        ['Follow-up protocol / results','research/04_news_rl/TURNOVER_PROTOCOL.md; out/turnover_development_002.json'],
        ['Turnover run / policies','data/runs/turnover_development_002/'],
        *([['Inner-validation protocol / results','research/04_news_rl/INNER_VALIDATION_PROTOCOL.md; out/inner_validation_development_003.json'],
           ['Latest run / locked selection','data/runs/inner_validation_development_003/']] if latest else []),
        ['Report generator','research/04_news_rl/build_report.py'],
    ],[140,359])
    p('Sources: repository allenyan513/quant-lab; public archive yumoxu/stocknet-dataset, revision 330708b5ddc359961078bef469f43f48992fd6e4. Metrics in this report are generated directly from saved local experiment JSON/CSV files.','Small2')
    hashes=[(p.name,hashlib.sha256(p.read_bytes()).hexdigest()[:20]) for p in [PRED,OLD,RUN/'comparison.json',*([latest_run/'comparison.json'] if latest else [])]]
    p('Source SHA-256 prefixes: '+ '; '.join(f'{name}: {digest}' for name,digest in hashes)+'.','Small2')

    destination.parent.mkdir(parents=True,exist_ok=True)
    def decorate(canvas,doc):
        canvas.setTitle('Quant Lab — Cumulative Development Results — 4 December 2026')
        canvas.setAuthor('Noah Crouse / Quant Lab')
        canvas.setStrokeColor(colors.HexColor('#D4DEE5'));canvas.line(48,48,547,48)
        canvas.setFillColor(GRAY);canvas.setFont('Arial',8)
        canvas.drawString(48,33,'QUANT LAB  •  DEVELOPMENT RESULTS  •  4 DEC 2026')
        canvas.drawRightString(547,33,str(doc.page))
    SimpleDocTemplate(str(destination),pagesize=(595,842),rightMargin=48,leftMargin=48,
                      topMargin=45,bottomMargin=62).build(story,onFirstPage=decorate,onLaterPages=decorate)
    print('LIBRARY_OUTPUT='+json.dumps(str(destination.resolve())))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    build(parser.parse_args().output)
