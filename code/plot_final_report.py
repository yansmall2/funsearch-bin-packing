"""Recreate the report's figures and numerical tables.

Run python -B plot_final_report.py from code/ with the pinned Matplotlib version.
The archived counts suffice. No benchmark download or model calls are needed.
"""
import csv
from statistics import mean
from collections import Counter
import argparse
import json
from pathlib import Path
import matplotlib as mpl
mpl.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D
from matplotlib import font_manager as fm

navy, teal, orange, gray = "#183452", "#006C71", "#BA4A23", "#51667B"
font = 'Times New Roman' if 'Times New Roman' in fm.get_font_names() else 'DejaVu Serif'
mpl.rcParams.update({'font.family': font,'font.size':12,'axes.labelcolor':'black',
    'text.color':'black','axes.spines.top':False,'axes.spines.right':False,
    'axes.spines.left':False,'axes.edgecolor':'#92A4B4','xtick.color':'black',
    'ytick.color':'black','xtick.major.size':0,'ytick.major.size':0,
    'xtick.major.pad':4,'ytick.major.pad':4,'axes.axisbelow':True})
width = 16 / 2.54

def export(fig, path):
    """Keep the physical size fixed at the width of the Word text block."""
    fig.savefig(path, dpi=360,facecolor="white")
    plt.close(fig)

def curves(data, out):
    """For each measured event update the best bin total, with BF as step zero."""
    fig,axes=plt.subplots(1,4,figsize=(width,2.14),sharey=True)
    fig.subplots_adjust(left=.055,right=.966,top=.805,bottom=.335,wspace=.25)
    colors=[teal,orange,navy]
    for ax,group,label in zip(axes,'ABCD',['A','B','C','D']):
        ax.set_title(label,fontsize=12,weight='bold',pad=3)
        ax.set_xlim(0,200)
        ax.set_ylim(-.18,5.22)
        ax.set_yticks([0,1,2,3,4,5])
        ax.set_xticks([0,60,200])
        ax.grid(axis='y',linewidth=.6,color='#DAE2E9')
        ax.axvline(60,color='#8095A5',lw=.9,ls=':')
        runs=sorted([r for r in data['runs'] if r['arm']==group],key=lambda r:r['seed'])
        assert [r['seed'] for r in runs]==[101,202,303]
        for r,clr,ls in zip(runs,colors,['-','--',':']):
            vectors=data['search_count_vectors']
            bf=sum(vectors[r['seed_counts']['-2']])
            gain=[0]
            for event in r['events']:
                measurement=event[3]
                step=bf-sum(vectors[measurement[1]]) if measurement else 0
                gain.append(max(gain[-1],step))
            assert len(gain)==201 and abs((bf-gain[-1])/30-r['best_search'])<1e-8
            ax.step(range(201),gain,where='post',color=clr,lw=1.8,ls=ls)
    handles=[Line2D([],[],c=c,lw=2,ls=s,label='Seed '+str(v)) for c,s,v in zip(colors,['-','--',':'],[101,202,303])]
    fig.legend(handles=handles,loc='lower center',bbox_to_anchor=(.5,-.02),ncol=3,frameon=False,columnspacing=1.4,handlelength=1.6,handletextpad=.4)
    export(fig,out/'search.png')

def outcomes(final,out):
    """Plot ordered OR3 deltas with separate positions for each rule."""
    methods=final['splits']['or3']
    fig,ax=plt.subplots(figsize=(width,1.82))
    fig.subplots_adjust(left=.065,right=.988,bottom=.20,top=.75)
    ax.axhline(0,c=gray,lw=.8)
    for i,(key,color) in enumerate([('B_seed101',teal),('D_seed202',orange)]):
        diff=methods[key]['delta_to_bf']
        assert diff==[x-y for x,y in zip(methods[key]['counts'],methods['BF']['counts'])]
        assert (sum(diff),sum(x<0 for x in diff),sum(x>0 for x in diff))==[(-17,12,0),(11,3,8)][i]
        ax.bar([j+(.19 if i else -.19) for j in range(20)],diff,width=.36,color=color,
               label=['B/101  (−17 total)','D/202  (+11 total)'][i])
    ax.set(ylim=(-3.3,3.3),xlim=(-.6,19.6),yticks=[-3,0,3])
    ax.set_xticks(list(range(0,20,2))+[19],[f'{i:02d}' for i in list(range(0,20,2))+[19]])
    ax.grid(axis='y',color='#DDE4EB',lw=.6)
    ax.legend(loc='lower center',bbox_to_anchor=(.5,1),frameon=False,ncol=2,borderaxespad=0,handlelength=1,handletextpad=.45)
    export(fig,out/'or3.png')


def table_rows(short, long, final, replay):
    """Return the unrounded seed and group summaries behind Tables 2–4."""
    def by_id(data):
        """Index independent studies by arm and seed, never by completion order."""
        return {(r["arm"], r["seed"]): r for r in data["runs"]}

    table2, table3, table4 = [], [], []
    early, late = by_id(short), by_id(long)
    for arm in "ABCD":
        seeds = (101, 202, 303)
        block = []
        for seed in seeds:
            key = arm, seed
            label = f"{arm}_seed{seed}"
            test = sum(final["splits"]["test"][label]["delta_to_bf"])
            or3 = sum(final["splits"]["or3"][label]["delta_to_bf"])
            block.append(dict(arm=arm, seed=seed, search60=early[key]["best_search"],
                              validation60=mean(early[key]["validation_counts"]),
                              test_delta=test, or3_delta=or3, search200=late[key]["best_search"],
                              validation200=mean(late[key]["validation_counts"])))
        table2.extend(block)
        table2.append(dict(arm=arm, seed="mean", **{
            k: mean(row[k] for row in block) for k in block[0] if k not in ("arm","seed")}))
        group = [late[arm, seed] for seed in seeds]

        def total(field):
            """Add the three recorded metrics for a single arm."""
            return sum(r["metrics"][field] for r in group)

        statuses = Counter(long["status_values"][event[2]] for r in group for event in r["events"])
        assert sum(statuses.values()) == 600
        table3.append(dict(arm=arm, full_attempts=total("candidate_full_evaluations"),
                           skips=statuses["behavior_skip"], errors=statuses["candidate_error"],
                           output_per_request=total("output_tokens_reported") / 600,
                           generation_s=total("generation_seconds") / 3,
                           evaluation_s=total("evaluation_seconds") / 3,
                           total_s=mean(r["inclusive_seconds"] for r in group),
                           exact_hits=statuses["text_cache_hit"], audits=total("audits"),
                           audit_count_mismatches=total("audit_count_mismatches")))
    for policy in ("off","32","128"):
        modes = [r["modes"][policy] for r in replay["runs"]]
        # The comparison is paired by stream. A skip can beat its representative
        # without improving the run's best score.
        table4.append(dict(
            probes=policy, attempts=sum(m["candidate_full_evaluations"] for m in modes),
            skips=sum(m["behavior_skips"] for m in modes),
            better_skips=sum(m.get("skip_outcomes",{}).get("better",0) for m in modes),
            worse_runs=sum(m["best_search_mean_bins"] > r["modes"]["off"]["best_search_mean_bins"]
                           for m,r in zip(modes,replay["runs"],strict=True)),
            cpu_s=sum(m["policy_cpu_seconds"] for m in modes),
            bf_protected=sum(m["bf_protected_full_evaluations"] for m in modes)))
    return table2,table3,table4


def export_tables(evidence, data, final, out):
    """Verify the cost totals and export the report tables from the archived runs."""
    short=json.loads((evidence/'search-60.json').read_bytes())
    replay=json.loads((evidence/'probe-count-replay.json').read_bytes())
    recovery=json.loads((evidence/'extension-200.json').read_bytes())
    totals=[sum(r['metrics']['estimated_cost_reported'] for r in d['runs']) for d in [short,data]]
    print(f"Estimated CNY {sum(totals):.2f}, reserved CNY {recovery['cost_reservation_retained_cny']-totals[0]:.2f}")
    rows=table_rows(short,data,final,replay)
    for number, records in enumerate(rows, 2):
        with (out/f'table{number}.csv').open('w', newline='', encoding='utf-8') as stream:
            writer=csv.DictWriter(stream,fieldnames=records[0])
            writer.writeheader()
            writer.writerows(records)
    print(f"Tables 2-4 and Figures 1-2 written to {out}")


def main():
    """Load archived measurements only. Do not generate or evaluate new programs."""
    p=argparse.ArgumentParser()
    p.add_argument('--code',type=Path,default=Path(__file__).resolve().parent)
    p.add_argument('--out',type=Path,default=Path(__file__).resolve().parent/'outputs'/'report')
    args=p.parse_args()
    evidence=args.code/'evidence'
    data=json.loads((evidence/'search-200.json').read_bytes())
    final=json.loads((evidence/'final-60.json').read_bytes())
    args.out.mkdir(parents=True,exist_ok=True)
    curves(data,args.out)
    outcomes(final,args.out)
    export_tables(evidence,data,final,args.out)

if __name__=='__main__':
    main()
