"""Independent acoustic review for Korean singing. Does not equate ASR with a human pass.
All inputs/outputs remain local unless an explicitly authorized private transfer is configured.
"""
import argparse, csv, json, pathlib, re, subprocess, tempfile, unicodedata, wave
from collections import Counter

def hangul(s):
    return ''.join(c for c in unicodedata.normalize('NFC',s) if '가'<=c<='힣')

def coda(c):
    return '가'<=c<='힣' and (ord(c)-0xAC00)%28!=0

def risks(n):
    s=hangul(n['lyric'])
    ms=n['end_ms']-n['start_ms']
    out=[]
    if n.get('note_error') or n.get('overlap'): out.append('note_error')
    if not n.get('extension') and s and not n.get('phones'): out.append('no_phonemes')
    if any(x.get('error') for x in n.get('phones',[])): out.append('phoneme_error')
    if not s and not n.get('extension'): out.append('non_hangul_review')
    if len(s)>1: out.append('multiple_syllables')
    if s and ms/max(len(s),1)<100: out.append('short_under_100ms')
    if s and any(coda(c) for c in s) and ms/max(len(s),1)<130: out.append('short_coda')
    if any(x.get('duration_ms',0)<18 for x in n.get('phones',[])): out.append('very_short_phone')
    if n.get('phones') and any(not x.get('mapped') for x in n['phones']): out.append('unmapped_alias')
    return out

def align(ref,hyp):
    """Unit-cost Levenshtein alignment; returns each target-character status and insertion count."""
    a,b=len(ref),len(hyp)
    d=[[0]*(b+1) for _ in range(a+1)]
    for i in range(a+1): d[i][0]=i
    for j in range(b+1): d[0][j]=j
    for i in range(1,a+1):
        for j in range(1,b+1):
            d[i][j]=min(d[i-1][j]+1,d[i][j-1]+1,d[i-1][j-1]+(ref[i-1]!=hyp[j-1]))
    status=['missing']*a; i,j=a,b; inserted=0
    while i or j:
        if i and j and d[i][j]==d[i-1][j-1]+(ref[i-1]!=hyp[j-1]):
            status[i-1]='match' if ref[i-1]==hyp[j-1] else 'substitution'
            i-=1;j-=1
        elif i and d[i][j]==d[i-1][j]+1: i-=1
        else: inserted+=1;j-=1
    return d[a][b],status,inserted

def windows(notes):
    """Include every note exactly once, even extension/non-Hangul notes.
    Split at rests or bounded duration; artificial cuts and overlap are flagged.
    """
    out=[]; cur=[]; start=0; end=0
    for n in sorted(notes,key=lambda x:(x['start_ms'],x['track'],x['id'])):
        a,b=n['start_ms'],n['end_ms']
        if cur and (a-end>=320 or a-start>=7000):
            out.append(dict(notes=cur,start_ms=start,end_ms=end,artificial_cut=a-end<320))
            cur=[]
        if not cur: start=a;end=b
        else: end=max(end,b)
        cur.append(n)
    if cur:out.append(dict(notes=cur,start_ms=start,end_ms=end,artificial_cut=False))
    return out

def read_audio_clip(wav,out,start,end,tempo):
    subprocess.run(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-y',
                    '-ss',f'{max(0,start)/1000:.4f}',
                    '-t',f'{max(1,end-max(0,start))/1000:.4f}','-i',str(wav),
                    '-af',f'atempo={tempo}','-ac','1','-ar','16000',str(out)],
                    check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def audit(manifest,wav,output,approved=None,model_name='medium',skip_asr=False):
    notes=json.loads(pathlib.Path(manifest).read_text(encoding='utf-8'))
    if not isinstance(notes,list) or not notes: raise ValueError('Empty manifest')
    ids=[n['id'] for n in notes]
    if len(ids)!=len(set(ids)): raise ValueError('Duplicate note IDs')
    if any(n['end_ms']<=n['start_ms'] for n in notes): raise ValueError('Non-positive note duration')
    out=pathlib.Path(output);out.mkdir(parents=True,exist_ok=True)
    ordered=sorted(notes,key=lambda n:(n['start_ms'],n['track'],n['id']))
    intended=''.join(hangul(n['lyric']) for n in ordered if not n.get('extension'))
    independent_reference=hangul(pathlib.Path(approved).read_text(encoding='utf-8')) if approved else None
    reference_match=bool(independent_reference) and intended==independent_reference
    with wave.open(str(wav),'rb') as wf: audio_ms=1000*wf.getnframes()/wf.getframerate()
    if not skip_asr:
        from faster_whisper import WhisperModel
        model=WhisperModel(model_name,device='cpu',compute_type='int8')
    review=[]; phrase_rows=[]
    with tempfile.TemporaryDirectory() as tmp:
        for idx,g in enumerate(windows(notes)):
            nn=g['notes']; target=''; owners=[]; prev_end=-1; overlap=False
            for n in nn:
                if n['start_ms']<prev_end-1: overlap=True
                prev_end=max(prev_end,n['end_ms'])
                if not n.get('extension'):
                    chars=hangul(n['lyric']);target+=chars;owners.extend([n['id']]*len(chars))
            states={n['id']:[] for n in nn}
            hypotheses=[]; metrics=[]
            if target and not skip_asr and g['end_ms']<=audio_ms+100:
                for rate in (1.0,0.65):
                    clip=pathlib.Path(tmp)/f'{idx}_{rate}.wav'
                    read_audio_clip(wav,clip,g['start_ms']-50,g['end_ms']+60,rate)
                    segments,_=model.transcribe(str(clip),language='ko',beam_size=5,temperature=0,
                                                  condition_on_previous_text=False,vad_filter=False,
                                                  initial_prompt=None)
                    hyp=hangul(''.join(x.text for x in segments));hypotheses.append(hyp)
                    dist,st,insertions=align(target,hyp)
                    metrics.append(dict(edit_distance=dist,cer=dist/len(target),insertions=insertions))
                    for owner,state in zip(owners,st): states[owner].append(state)
            exact=len(hypotheses)==2 and all(h==target for h in hypotheses) and bool(target)
            phrase_rows.append(dict(index=idx,start_ms=g['start_ms'],end_ms=g['end_ms'],
                                    expected=target,heard_original=hypotheses[0] if hypotheses else '',
                                    heard_slow=hypotheses[1] if len(hypotheses)>1 else '',
                                    metrics=metrics,asr_exact_both=exact,overlap=overlap,
                                    artificial_cut=g['artificial_cut'],
                                    human_listening='NOT_REVIEWED'))
            for n in nn:
                fl=risks(n)
                if overlap:fl.append('concurrent_or_overlapping_notes')
                if n['end_ms']>audio_ms+100:fl.append('outside_audio')
                if g['artificial_cut']:fl.append('window_boundary_review')
                if n.get('extension'):
                    asr='EXTENSION_REVIEW'
                elif not states[n['id']]:asr='NOT_TESTED'
                elif all(x=='match' for x in states[n['id']]) and exact:asr='MATCH_BOTH'
                else:asr='NEEDS_REVIEW'
                review.append(dict(id=n['id'],track=n['track'],start_ms=n['start_ms'],end_ms=n['end_ms'],
                                   duration_ms=n['end_ms']-n['start_ms'],tone=n['tone'],lyric=n['lyric'],
                                   aliases=' | '.join(str(x.get('mapped','')) for x in n.get('phones',[])),
                                   risks=';'.join(fl),window=idx,asr=asr,human_listening='NOT_REVIEWED'))
    if set(x['id'] for x in review)!=set(ids) or len(review)!=len(ids):raise AssertionError('Coverage lost')
    with (out/'notes.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(review[0]));w.writeheader();w.writerows(review)
    (out/'phrases.json').write_text(json.dumps(phrase_rows,ensure_ascii=False,indent=2),encoding='utf-8')
    summary=dict(notes=len(notes),covered_notes=len(review),phrases=len(phrase_rows),
                 exact_asr_both=sum(x['asr_exact_both'] for x in phrase_rows),
                 note_status=dict(Counter(x['asr'] for x in review)),
                 risk_counts=dict(Counter(r for x in review for r in x['risks'].split(';') if r)),
                 reference_supplied=bool(approved),reference_match=reference_match,
                 human_verified=0,final_approved=False,
                 disclaimer='ASR alignment is a screening signal, not proof of syllable pronunciation.')
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=True))
    return summary

def main():
    p=argparse.ArgumentParser();p.add_argument('manifest');p.add_argument('wav');p.add_argument('output')
    p.add_argument('--approved-lyrics');p.add_argument('--model',default='medium');p.add_argument('--skip-asr',action='store_true')
    a=p.parse_args();audit(a.manifest,a.wav,a.output,a.approved_lyrics,a.model,a.skip_asr)
if __name__=='__main__':main()
