import json,random,sys,time,os
import numpy as np,torch
from transformers import AutoTokenizer,AutoModelForSequenceClassification,get_linear_schedule_with_warmup
from sklearn.metrics import roc_auc_score as auc
name,rev,variant,epochs=sys.argv[1],sys.argv[2],sys.argv[3],int(sys.argv[4])
TE={'independent-release','independent-2026-12-28','forward-2026-12-28','forward-2026-12-29','weekly','memory-review'}
D=json.load(open('lab/pairs.json',encoding='utf8'));torch.set_num_threads(os.cpu_count());remote='gte' in name
tok=AutoTokenizer.from_pretrained(name,revision=rev)
def text(d,s):
    t=d['ta' if s=='a' else 'tb']
    return (f"[{int(t[8:10])}일 {t[11:16]}] " if variant=='time' and t else '')+d[s]
def batch(rows,flip):
    x=[(text(d,'b'),text(d,'a')) if f else (text(d,'a'),text(d,'b')) for d,f in zip(rows,flip)]
    return tok([p for p,_ in x],[q for _,q in x],padding=True,truncation=True,max_length=128,return_tensors='pt')
def fit(rows,seed,log=''):
    torch.manual_seed(seed);rng=random.Random(seed)
    m=AutoModelForSequenceClassification.from_pretrained(name,revision=rev,num_labels=1,trust_remote_code=remote,torch_dtype=torch.float32)
    # Old samples are plain, later ones hard. Each pair counts once per epoch, in a random order of its titles.
    opt=torch.optim.AdamW(m.parameters(),lr=2e-5,weight_decay=.01);B=16;steps=epochs*(len(rows)//B+1);sch=get_linear_schedule_with_warmup(opt,steps//10,steps)
    m.train();t=time.time()
    for e in range(epochs):
        o=rows[:];rng.shuffle(o);o=[r for k in range(0,len(o),B*20) for r in sorted(o[k:k+B*20],key=lambda d:len(d['a']+d['b']))]
        bs=[o[k:k+B] for k in range(0,len(o),B)];rng.shuffle(bs);L=0
        for b in bs:
            y=torch.tensor([.95 if d['y'] else .05 for d in b]);l=torch.nn.functional.binary_cross_entropy_with_logits(m(**batch(b,[rng.random()<.5 for _ in b])).logits.view(-1).float(),y)
            l.backward();torch.nn.utils.clip_grad_norm_(m.parameters(),1.);opt.step();sch.step();opt.zero_grad();L+=l.item()
        print(log,'epoch',e,'loss %.3f'%(L/len(bs)),'%.0fs'%(time.time()-t),flush=True)
    return m.eval()
@torch.no_grad()
def pred(m,rows):
    out=[]
    for k in range(0,len(rows),32):
        b=rows[k:k+32];out+=((m(**batch(b,[0]*len(b))).logits.view(-1)+m(**batch(b,[1]*len(b))).logits.view(-1))/2).float().tolist()
    return out
def report(rows,p,n):
    y=np.array([d['y'] for d in rows]);p=np.array(p);o=np.argsort(-p);h=np.cumsum(y[o]);pr=h/np.arange(1,len(y)+1);print(n,len(y),'auc %.4f'%auc(y,p),'recall at precision .98 %.3f .95 %.3f'%tuple(max([h[k]/y.sum() for k in range(len(y)) if pr[k]>=q] or [0]) for q in(.98,.95)),flush=True)
res={}
early=[d for d in D if d['o'] not in TE];late=[d for d in D if d['o'] in TE];ban={d['l'] for d in late}|{d['r'] for d in late};early=[d for d in early if not {d['l'],d['r']}&ban]
print('early',len(early),'late',len(late))
m=fit(early,0,'early');p=pred(m,late);res['late']=[[d['l'],d['r'],q] for d,q in zip(late,p)];report(late,p,'LATE all')
for o in sorted(TE):r=[(d,q) for d,q in zip(late,p) if d['o']==o];report([d for d,_ in r],[q for _,q in r],o)
json.dump(res,open('result.json','w'));del m
G=sorted({d['g'] for d in D});random.Random(0).shuffle(G);fold={g:k%5 for k,g in enumerate(G)};A=[]
for k in range(5):
    te=[d for d in D if fold[d['g']]==k];m=fit([d for d in D if fold[d['g']]!=k],0,f'fold {k}');p=pred(m,te);A+=list(zip(te,p));res['cv']=[[d['l'],d['r'],q] for d,q in A];json.dump(res,open('result.json','w'));del m
report([d for d,_ in A],[q for _,q in A],'CV all')
for o in sorted(TE):r=[(d,q) for d,q in A if d['o']==o];report([d for d,_ in r],[q for _,q in r],'CV '+o)
