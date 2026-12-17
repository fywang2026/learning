"""Compare two completed ABC evaluations. There is no generation or API client here."""
import argparse
from collections import Counter
import csv
import hashlib
import html
import json
import os
from pathlib import Path
import sys


OUT = Path(__file__).resolve().parent
RUNTIME = OUT.parents[2]
REPORTS = (Path(os.environ["SILK_ROAD_WORKSPACE"]) / "任务报告"
           if "SILK_ROAD_WORKSPACE" in os.environ else OUT.parents[1])
OLD = REPORTS / '2026-11-13_修复后ABC与上一轮对比' / 'study/comparison'
NEW = REPORTS / OUT.parent.name / 'study/comparison'
WINDOWS = {'pre_release': 'H1–8', 'post_release': 'H9–24', 'full': 'H1–24'}
VIEWS = {'raw': '原频次', 'exact': '完全原文去重'}
STANCE_NAMES = {'positive': '正向', 'negative': '负向', 'neutral': '中立', 'conditional': '条件性',
                'mixed': '混合', 'unclear': '不明确', '__FAILED__': '判定失败'}
FILES = {'target': '04_target/target_metrics.json', 'fine': '04_target/fine_issues/fine_issue_metrics.json',
         'background': '03_report/多维指标.json', 'generation': '03_report/生成尝试与实际发布统计.json',
         'status': 'postrun_status.json'}


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def rows(path):
    with path.open(encoding='utf-8-sig') as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() if hasattr(hashlib, 'file_digest') else _stream_sha(stream)


def _stream_sha(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b''):
        digest.update(block)
    return digest.hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def write_csv(path, data):
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(data[0].keys()))
        writer.writeheader()
        writer.writerows(data)


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def load(directory):
    obj = {key: read(directory / name) for key, name in FILES.items()}
    status = obj['status']['status']
    require(status in ('complete', 'complete_archived'), f'评价尚未完成 {directory} {status}')
    require(obj['status'].get('condition_candidates_pending', 0) == 0, '需要先完成本轮既有的条件候选处置')
    require(obj['status'].get('metric_checks', 'passed') == 'passed', '既有评价数值检查尚未通过')
    obj['profile'] = read(directory.parent / 'evaluation_profile.json')
    obj['directory'] = directory
    return obj


def target_rows(batch, name):
    result = []
    for arm in 'ABC':
        for window in WINDOWS:
            w = batch['target']['sources'][arm][window]
            for view in VIEWS:
                s = w[view]
                n = s['source']['n_input']
                fine = batch['fine']['sources'][arm][window][view]
                require(n == fine['n'], f'同案/细项分母不一致 {arm}/{window}/{view}')
                result.append(dict(轮次=name, 组=arm, 时段=WINDOWS[window], 计数=VIEWS[view],
                    全场发布=w['total_generated'], 确认同案=w['confirmed_target_posts'],
                    同案节点=w['confirmed_target_agents'], 入列=n, 独立原文=s['source']['n_unique_original'],
                    同文本语境分歧数=len(w['exact_context_disagreements']),
                    可投影原文或记录=s['source_lda']['n_valid'], 主题重合=s['lda']['overlap'], 总JSD=s['lda']['jsd'],
                    主题态度重合=s['dimensions']['lda_stance']['observable_overlap'] if n else None,
                    角度态度重合=s['dimensions']['domain_stance']['observable_overlap'] if n else None,
                    重复率=s['source']['duplicate_rate'] if n else None,
                    细项数=len(fine['covered_reference_issues']), 参考细项数=fine['reference_issue_count'],
                    未判态度=s['source']['dimensions']['stance']['n_unavailable'],
                    态度=json.dumps(s['source']['stance_counts'], ensure_ascii=False,sort_keys=True)))
    return result


def overall_rows(batch, name):
    index = {(r['source'],r['window'],r['view']): r for r in batch['background']['comparisons']}
    result = []
    for arm in 'ABC':
        source = batch['background']['sources'][arm]['full']['raw']
        ref = index[arm, 'full', 'raw']
        result.append(dict(轮次=name,组=arm,发布=source['n_input'],独立原文=source['n_unique_original'],
            重复率=source['duplicate_rate'],主题重合=ref['lda_overlap'],主题态度重合=ref['dimensions']['lda_stance']['observable_overlap'],
            角度态度重合=ref['dimensions']['domain_stance']['observable_overlap']))
    return result


def publication_rows(batch, name):
    result=[]
    for arm in 'ABC':
        g=batch['generation'][arm]; reasons=g['decision_counts']
        result.append(dict(轮次=name,组=arm,尝试=g['raw_attempts'],跳过=g['skipped_attempts'],
            无新增观点跳过=reasons.get('skipped_no_new_point',0),
            同节点原文重复跳过=reasons.get('skipped_exact_own_duplicate',0),
            其余跳过=g['skipped_attempts']-sum(reasons.get(k,0) for k in ('skipped_no_new_point','skipped_exact_own_duplicate')),
            实际发布=g['actual_posted']['records'],失败请求=g['failed_requests']))
    return result


def fine_rows(old, new):
    ref = old['fine']['reference']
    result = []
    for arm in 'ABC':
        for window in WINDOWS:
            for view in VIEWS:
                a, b = [batch['fine']['sources'][arm][window][view] for batch in (old, new)]
                for key, r in ref['claims'].items():
                    before, after = a['claims'][key], b['claims'][key]
                    x,y=before['count'],after['count']
                    result.append(dict(组=arm,时段=WINDOWS[window],计数=VIEWS[view],细项=key,主张=r['label'],
                        参考数量=r['count'],参考分母=ref['n'],旧数量=x,旧分母=a['n'],新数量=y,新分母=b['n'],
                        变化='本轮新增覆盖' if y and not x else '上轮覆盖而本轮缺失' if x and not y else '持续覆盖' if x and y else '均未覆盖',
                        旧占比=before['rate'],新占比=after['rate']))
    return result


def config_summary(batch, name):
    result=[]
    for arm in 'ABC':
        config=read(batch['directory'].parent/'configs'/f'{arm}.yaml')
        agents=config['agents']; assets={}
        for key in ('related_training_reference','fact_focus','case_kol','source_context','role_grounding'):
            spec=agents.get(key)
            if spec and spec.get('enabled'):
                path=Path(spec['path'])
                require(sha(path)==spec['sha256'],f'配置资产SHA已变 {arm}/{key}')
                assets[key]=read(path)
        rel=assets['related_training_reference']
        result.append(dict(轮次=name,组=arm,训练组=len(rel['training_record_ids']),
            焦点材料=len(assets['fact_focus']['materials']),关联候选=len(rel['candidates']),案例关联=len(rel['relations']),
            KOL节点=len(assets['case_kol']['nodes']),职责档案=len(assets.get('role_grounding',{}).get('profiles',[])),
            来源精细标注数=len(assets.get('source_context',{}).get('sources',{}))))
    return result


def checked_signatures(batch):
    p=batch['profile']; d = batch['directory']
    result = {}
    for key in ('test_reference','target_reference','target_definition','reference_claims','identity_bridge_policy',
                'evaluation_input_repairs','object_scope_policy','topic_alias_policy','dimension_profile','repair_policy'):
        spec=p[key]
        if isinstance(spec,dict):
            fingerprint=sha(Path(spec['path']))
            require(fingerprint==spec['sha256'], f'绑定文件内容有变化 {key}')
        else:
            fingerprint=sha(Path(spec))
        result[key]=fingerprint
    result.update({k:p[k] for k in ('target_case_id','activation_hour','expected_test_records','expected_target_records',
                                     'max_membership_input_chars','membership_protocol','target_recall_additions')})
    result['model_sha256']=sha(Path(p['frozen_stage1'])/'02_lda/model.joblib')
    result['fine_policy']=batch['fine']['policy_sha256']
    for field,f,source in [('target_reference','04_target/joined_target_documents.jsonl','target_reference'),
                           ('test_reference','03_report/joined_documents.jsonl','test')]:
        records={}
        for r in rows(d/f):
            if r['source']==source:
                key=r['record_id']
                require(key not in records, f'参考组ID重复 {key}')
                records[key]=[r.get(k) for k in ('raw_hash','text','analysis_text','valid','theta','stance','stance_status','domains','domain_status')]
        expected=p['expected_target_records' if source=='target_reference' else 'expected_test_records']
        require(len(records)==expected, f'{source}有{len(records)}条，需要{expected}条')
        binding=json.dumps(records,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
        result[field+'_evaluated']=hashlib.sha256(binding).hexdigest()
    return result


def joint_plot(old, new, out):
    sys.path.insert(0,str(RUNTIME/'tools'))
    from paired_grounded_postrun import tsne_plot
    selected=[]; labels={'test':'C01真实参考'}; arms=[]
    for batch,name,tag in ((old,'11月13日','旧'),(new,'本轮','新')):
        for arm in 'ABC':
            key=tag+arm; arms.append({'id':key,'label':name+' '+arm}); labels[key]=name+' '+arm
        for r in rows(batch['directory']/'04_target/joined_target_documents.jsonl'):
            if r['source']=='target_reference':
                if tag=='新': continue
                key='test'
            elif r['source'] in ('A','B','C') and r['hour']>=batch['profile']['activation_hour'] and r['target_membership']=='yes':
                key=tag+r['source']
            else:
                continue
            selected.append({**{k:r.get(k) for k in ('doc_id','raw_hash','theta','valid','dominant_topic','stance','stance_status')},'source':key})
    profile={**new['profile'],'arms':arms}
    root=out/'共同投影'; tsne_plot(selected,root,labels,profile)
    target=root/'03_report/plots/tsne_parameters.json'
    params=read(target)
    params.update(note='H9–24两轮ABC确认同案发言及同一121组参考共用一次投影；原文完全相同时共用坐标；投影不参与评分。',
                  source_counts=dict(Counter(r['source'] for r in selected)),projection_fit_count=1,exploratory=True)
    write_json(target,params)
    focus_c_plot(target.parent)


def focus_c_plot(folder):
    import math
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    pts=read(folder/'tsne_coordinates.json')
    sources=[('test','真实 C01 参考'),('旧C','上轮 C 组'),('新C','本轮 C 组')]
    colors={f'T{i+1:02d}':plt.get_cmap('tab20')(i) for i in range(6)}
    fig,axes=plt.subplots(1,3,figsize=(13,5.1),sharex=True,sharey=True)
    reference=[p for p in pts if p['source']=='test']
    for ax,(source,label) in zip(axes,sources):
        group=[p for p in pts if p['source']==source]
        if source!='test':
            ax.scatter([r['x'] for r in reference],[r['y'] for r in reference],marker='x',alpha=.28,color='#758581',s=23,linewidths=.75)
        for topic,color in colors.items():
            sub=[p for p in group if p['dominant_topic']==topic]
            ax.scatter([r['x'] for r in sub],[r['y'] for r in sub],color=color,alpha=.72,s=[12+8*math.log1p(r['frequency']) for r in sub],edgecolors='none')
        ax.set_title(label+f"\n{sum(r['frequency'] for r in group)} 条 · {len(group)} 种原文")
        ax.set_xlabel('t-SNE 1');ax.grid(alpha=.12)
    axes[0].set_ylabel('t-SNE 2')
    handles=[Line2D([],[],marker='o',ls='',color=col,label=topic) for topic,col in colors.items()]
    handles.append(Line2D([],[],marker='x',ls='',color='#758581',label='真实参考位置'))
    fig.suptitle('C01 开放后两轮 C 组与真实讨论的主题分布',fontsize=15)
    fig.legend(handles=handles,loc='lower center',ncol=len(handles),frameon=False)
    fig.tight_layout(rect=(0,.10,1,.91))
    for suffix in ('png','pdf','svg'):
        fig.savefig(folder/('C组与真实参考_共同坐标.'+suffix),dpi=160,bbox_inches='tight')
    plt.close(fig)


def pct(v):
    return '—' if v is None else f'{100*v:.2f}%'


def delta(a,b):
    return '—' if a is None or b is None else f'{100*(b-a):+.2f}'


class Report:
    def __init__(self, title):
        self.md=['# '+title]; self.html=['<h1>'+html.escape(title)+'</h1>']

    def para(self, text):
        self.md.append(text); self.html.append('<p>'+html.escape(text)+'</p>')

    def header(self, text):
        self.md.append('## '+text); self.html.append('<h2>'+html.escape(text)+'</h2>')

    def table(self, header, body):
        self.md.append('\n'.join('| '+' | '.join(map(str,row))+' |' for row in [header,['---']*len(header),*body]))
        def tr(row, tag):
            return '<tr>'+''.join(f'<{tag}>'+html.escape(str(c))+f'</{tag}>' for c in row)+'</tr>'
        self.html.append('<div class="scroll"><table><thead>'+tr(header,'th')+'</thead><tbody>'+''.join(tr(row,'td') for row in body)+'</tbody></table></div>')

    def link(self, title, path, image=False):
        self.md.append(('!' if image else '')+f'[{title}]({path})')
        safe=html.escape(path,quote=True); title=html.escape(title)
        self.html.append(f'<a href="{safe}"><img src="{safe}" alt="{title}"></a>' if image else f'<p><a href="{safe}">{title}</a></p>')

    def save(self, out, stem):
        (out/(stem+'.md')).write_text('\n\n'.join(self.md)+'\n',encoding='utf-8')
        style='body{font:16px/1.65 system-ui,sans-serif;color:#233344;max-width:1180px;margin:32px auto;padding:0 20px} h1,h2{color:#193b4c}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}td,th{border-bottom:1px solid #ced9db;padding:7px 9px;text-align:left}thead{background:#e9f1f2}tr:nth-child(even){background:#f7f9fa}.scroll{overflow:auto}a{color:#065f70}img{width:100%;height:auto}'
        doc='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+html.escape(self.md[0][2:])+'</title><style>'+style+'</style><main>'+''.join(self.html)+'</main></html>'
        (out/(stem+'.html')).write_text(doc,encoding='utf-8')


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--baseline-only',action='store_true')
    cli.add_argument('--current',type=Path,default=NEW)
    cli.add_argument('--out',type=Path,default=OUT)
    opts=cli.parse_args(); out=opts.out; out.mkdir(exist_ok=True,parents=True)
    old=load(OLD); old_sign=checked_signatures(old)
    ot=target_rows(old,'11月13日'); ob=overall_rows(old,'11月13日')
    if opts.baseline_only:
        write_json(out/'11月13日正式基线.json',dict(directory=str(OLD),bindings=old_sign,target=ot,background=ob,
                   fine={a:old['fine']['sources'][a]['post_release']['raw']['covered_reference_issues'] for a in 'ABC'}))
        print('旧基线核对完成。'); return
    new=load(opts.current); new_sign=checked_signatures(new)
    differences=[k for k in old_sign if old_sign[k]!=new_sign[k]]
    require(not differences, '新旧评价数据或协议不一致 '+','.join(differences))
    require(old['fine']['reference']==new['fine']['reference'],'细项参考分布有变化')
    nt=target_rows(new,'本轮'); nb=overall_rows(new,'本轮'); fines=fine_rows(old,new)
    write_csv(out/'C01各窗口与两种计数.csv',ot+nt); write_csv(out/'完整347组背景对照.csv',ob+nb)
    write_csv(out/'16项具体主张逐项变化.csv',fines)
    joint_plot(old,new,out)
    report=Report('两轮 ABC 的整体拟合与 C01 具体观点')
    report.para('对照为11月13日最后一轮正式ABC。两轮均使用24小时、A全部材料、B仅移除C01本组、C从第9小时起开放事实包。完整347组测试评价总体讨论；C01的121组真实参考单独评价该案例。')
    target_ref=read(Path(new['profile']['target_reference']['path']))
    background_ref=read(Path(new['profile']['test_reference']['path']))
    target_ids={r['id'] for r in target_ref}; background_ids={r['id'] for r in background_ref}
    target_hashes={r['source_text_sha256'] for r in target_ref}; background_hashes={r['source_text_sha256'] for r in background_ref}
    require(all(r['partition']=='train' for r in target_ref) and all(r['partition']=='test' for r in background_ref),'参考分区变化')
    require(not (target_ids & background_ids or target_hashes & background_hashes),'目标与背景参考有重叠')
    report.para('121组是训练集中主归属C01的多阶段讨论。A可直接看到这些训练材料，因此其结果衡量重现；B和C均完整留出这121组。347组来自单独的测试分区，与这121组按记录编号和原文哈希均无交集。历史签署子集的55组未作为本次评分分母。')
    configs=config_summary(old,'11月13日')+config_summary(new,'本轮')
    write_csv(out/'两轮生成配置与训练资产.csv',configs)
    report.header('实际进入仿真的配置')
    report.table(list(configs[0]),[list(row.values()) for row in configs])
    report.para('职责档案指生成时可用的职责提示，来源精细标注数指有逐句标注的来源；其余来源仍按原文呈现。关联候选数量记录可供排序的训练片段数，单条发言实际读到的内容需查该节点的材料记录。')
    report.header('H9–24 C01 确认发言与真实参考')
    mainrows=[]
    for a,b in zip(ot,nt):
        if a['时段']!='H9–24' or a['计数']!='原频次':continue
        pair=lambda k:f'{a[k]} → {b[k]}'
        pp=lambda k:f'{pct(a[k])} → {pct(b[k])}'
        mainrows.append([a['组'],pair('确认同案'),pair('同案节点'),pair('独立原文'),pp('主题重合'),
                       delta(a['主题重合'],b['主题重合']), pp('主题态度重合'),pp('角度态度重合'),pair('细项数')])
    report.table(['组','同案条数','发言节点','独立原文','LDA重合','变化百分点','主题×态度','角度×态度','参考细项覆盖 /16'],mainrows)
    c_old=next(r for r in ot if (r['组'],r['时段'],r['计数'])==('C','H9–24','原频次'))
    c_new=next(r for r in nt if (r['组'],r['时段'],r['计数'])==('C','H9–24','原频次'))
    moves={k:(None if a is None or b is None else 100*(b-a)) for k in ('主题重合','主题态度重合','角度态度重合') for a,b in [(c_old[k],c_new[k])]}
    report.para(f"C组参与同案的节点由{c_old['同案节点']}个变为{c_new['同案节点']}个，实际发布由{c_old['入列']}条变为{c_new['入列']}条。"
        +'、'.join(k+'变化'+('不可计算' if v is None else f'{v:+.2f}个百分点') for k,v in moves.items())+'。')
    report.para('确认同案使用发言及其实际可见的直接上下文。表中“—”表示分母不足；入列原文很少的组须同时查看条数。LDA重合为各主题概率占比中较小值之和。联合重合加入文本所表达的态度或讨论角度。')
    old_c=old['target']['sources']['C']['post_release']['raw']; new_c=new['target']['sources']['C']['post_release']['raw']
    cats=read(new['directory']/'02_lda/topic_catalog.json')['topics']
    require(cats==read(old['directory']/'02_lda/topic_catalog.json')['topics'],'冻结主题词目录不一致')
    report.header('C 组具体向哪些主题移动')
    topics=[]
    for topic in cats:
        i=topic['index']
        r=new_c['reference_lda']['distribution'][i]
        before=old_c['source_lda']['distribution']; after=new_c['source_lda']['distribution']
        a=before[i] if before is not None else None; b=after[i] if after is not None else None
        topics.append([topic['topic_id'],topic['name'],pct(r),pct(a),pct(b),
                       '—' if a is None or b is None else f'{100*(abs(a-r)-abs(b-r)):+.2f}'])
    report.table(['主题','训练主题的代表词','真实份额','旧 C 份额','新 C 份额','向真实份额靠近的百分点'],topics)
    report.para('每条原文按其各主题概率计入份额。一条发言可以同时谈到数个主题。最后一列为旧绝对偏差减去新绝对偏差，正值表示与真实份额的距离缩小。')
    report.header('C01 的具体主张')
    f=[r for r in fines if r['组']=='C' and r['时段']=='H9–24' and r['计数']=='原频次']
    for status in ('本轮新增覆盖','上轮覆盖而本轮缺失'):
        matches=[r['细项']+' '+r['主张'] for r in f if r['变化']==status]
        report.para(status+'的细项有'+('、'.join(matches) if matches else '0项')+'。')
    report.table(['细项','用于核对的具体主张','真实条数 /121','旧 C 条数','新 C 条数','覆盖变化'],
                 [[r['细项'],r['主张'],r['参考数量'],r['旧数量'],r['新数量'],r['变化']] for r in f])
    report.para('一条发言可体现多个细项，每条每项最多计一次。这张表依据已保存的匹配原句统计候选证据，单项数量衡量覆盖频次。')
    report.header('逐窗核对 C 组话题与实际态度')
    report.para('121组真实C01原文按同一评价流程得到'+'、'.join(STANCE_NAMES.get(k,k)+str(n)+'条' for k,n in new_c['reference']['stance_counts'].items())+'。以下计数来自各条实际发言。')
    report.table(['轮次','时段','计数','入列','LDA重合','细项数 /16','文本态度计数','未判态度'],[
        [r['轮次'],r['时段'],r['计数'],r['入列'],pct(r['主题重合']),r['细项数'],
        '、'.join(f'{STANCE_NAMES.get(k,k)}{v}' for k,v in json.loads(r['态度']).items()) or '—',r['未判态度']]
        for r in ot+nt if r['组']=='C'])
    report.header('完整测试集与全场发言')
    report.table(['轮次','组','发布条数','独立原文','重复率','LDA重合','主题×态度','角度×态度'],
        [[r['轮次'],r['组'],r['发布'],r['独立原文'],pct(r['重复率']),pct(r['主题重合']),pct(r['主题态度重合']),pct(r['角度态度重合'])] for r in ob+nb])
    report.para('重复率分子是超过每种原文首次出现的额外记录，分母为全部发布记录。原频次反映讨论中反复出现的表达；去重口径让每种原文各占一票。')
    report.para('对C01，去重统计要求同一原文在同一组、同一时段的各个上下文中都确认为同案。上下文判定有分歧的原文按协议单列在窗口明细。')
    actions=publication_rows(old,'11月13日')+publication_rows(new,'本轮')
    report.header('发言机会与发布')
    report.table(list(actions[0]),[list(r.values()) for r in actions])
    report.para('一次发言机会可能以跳过结束。这张表可以区分实际发布量变化与模型请求机会变化；统计的是24小时全场行为。')
    report.header('共同投影')
    folder='共同投影/03_report/plots/'
    report.para('两轮A/B/C与121组C01参考共用一次t-SNE。仅纳入H9–24确认同案且有有效主题向量的生成发言，完全相同原文共享坐标。颜色表示主题或态度，图用于观察局部相似性。上面的重合量直接从冻结LDA与维度分布计算。')
    report.link('C组与真实参考按主题着色，共用全部七组的同一坐标',folder+'C组与真实参考_共同坐标.png',True)
    report.link('全部六组与真实参考按主题着色',folder+'共同tSNE_主题.png')
    report.link('按实际态度着色',folder+'共同tSNE_实际态度.png')
    report.link('矢量图',folder+'共同tSNE_主题.svg')
    report.link('共同投影坐标',folder+'tsne_coordinates.csv')
    report.link('共同投影参数',folder+'tsne_parameters.json')
    report.header('11月14日受控小测的证据范围')
    report.para('同输入小测检验事实来源与职责差异。节点接触和邻帖传播应由正式记录独立评价。')
    report.para('从11月13日至本轮，职责提示和来源呈现等一起变化；每种设置各有一轮。两轮差值可用于定位哪些观点变了，单项机制的因果贡献还需独立对照。')
    for name in ('C01各窗口与两种计数.csv','16项具体主张逐项变化.csv','完整347组背景对照.csv'):
        report.link(name,name)
    report.save(out,'两轮ABC整体与C01细项对照')
    write_json(out/'横向复核.json',dict(status='complete',baseline=str(OLD),current=str(opts.current),
                bindings=old_sign,common_projection_count=1,api_calls=0,simulation_restarts=0,
                focal_c=dict(before=c_old,after=c_new,overlap_delta_pp=moves,
                             gained=[r['细项']+' '+r['主张'] for r in f if r['变化']=='本轮新增覆盖'],
                             lost=[r['细项']+' '+r['主张'] for r in f if r['变化']=='上轮覆盖而本轮缺失']),
                source_metric_sha={label:{name:sha(batch['directory']/f) for name,f in FILES.items() if name!='status'} for label,batch in [('baseline',old),('current',new)]}))
    print('已生成两轮正式ABC比较与共同投影。')


if __name__=='__main__':
    main()
