"""Conservative video target ceiling derived from a completed authenticated probe."""
import math
import time

def video_budget(probe_bps,media_bps,maximum,receiver_limit=None):
    for value in (probe_bps,media_bps,maximum):
        if type(value) not in (int,float) or not math.isfinite(value) or value<0:
            raise ValueError('Invalid bandwidth measurement')
    # Count simultaneous received media, so the probe's leftover throughput is
    # not mistaken for the full path capacity. Keep room for audio and overhead.
    combined=probe_bps+min(media_bps,maximum+1_000_000)
    budget=int(min(maximum,combined*7/10-500_000))
    if receiver_limit is not None:
        if type(receiver_limit) is not int or not 250_000<=receiver_limit<=500_000_000:
            raise ValueError('Invalid receiver bitrate limit')
        budget=min(budget,receiver_limit)
    if budget<250_000:raise ValueError('Insufficient measured headroom; existing congestion control remains active')
    return budget

def apply_completed_probe(session,message):
    proof=getattr(session,'completed_bandwidth',None)
    inherited=getattr(session,'bandwidth_budget',None)
    if (not proof and inherited and message.get('id')==inherited['id']
            and time.monotonic()-inherited['completed']<120 and session.manager.active is session
            and session.authenticated and not session.close_task):
        limit=message.get('receiverLimit')
        if type(limit) is not int or not 250_000<=limit<=inherited['bps']:
            raise ValueError('An inherited budget can only be lowered for the new decoder configuration')
        applied=session.encoder.apply_network_budget(limit)
        session.bandwidth_budget={**inherited,'bps':applied}
        return {'id':inherited['id'],'bps':applied,'ceilingOnly':True,'congestionControlRetained':True}
    if (not proof or message.get('id')!=proof['id'] or time.monotonic()-proof['completed']>60
            or session.manager.active is not session or not session.authenticated or session.close_task):
        raise ValueError('A fresh completed measurement is required for this connection')
    maximum=min(session.encoder.maximum,getattr(session.encoder.source,'maximum',session.encoder.maximum))
    seconds=message.get('receivedSeconds',proof.get('seconds',1))
    if type(seconds) not in (int,float) or not math.isfinite(seconds) or not .001<=seconds<=30:
        raise ValueError('Invalid receiver measurement duration')
    probe=min(proof['bps'],proof.get('bytes',proof['bps']*seconds/8)*8/seconds)
    value=video_budget(probe,message.get('mediaBps',0),maximum,message.get('receiverLimit'))
    applied=session.encoder.apply_network_budget(value)
    session.bandwidth_budget={'id':proof['id'],'bps':applied,'completed':proof['completed']}
    return {'id':proof['id'],'bps':applied,'ceilingOnly':True,'congestionControlRetained':True}
