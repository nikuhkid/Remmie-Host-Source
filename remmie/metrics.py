"""Bounded component timings; contains no pixels, input values or credentials."""
from collections import deque
import math
import time
from threading import Lock


class Timings:
    def __init__(self, limit=300):
        self.values = deque(maxlen=limit)
        self.lock=Lock()

    def add(self, milliseconds):
        if math.isfinite(milliseconds) and milliseconds >= 0:
            with self.lock:self.values.append(milliseconds)

    def report(self):
        with self.lock:values=sorted(self.values)
        return {"samples": len(values), "median_ms": round(values[len(values)//2], 2) if values else None,
                "p95_ms": round(values[min(len(values)-1, math.ceil(len(values)*.95)-1)], 2) if values else None}


class MeasuredEncoder:
    def __init__(self, source, maximum=50_000_000):
        self.source = source
        self.maximum=maximum
        self.network_ceiling=None
        self.timings = Timings()
        self.frames = deque(maxlen=300)
        self.lock = Lock()

    @property
    def target_bitrate(self): return self.source.target_bitrate

    @target_bitrate.setter
    def target_bitrate(self, value): self.source.target_bitrate = min(value,self.maximum,self.network_ceiling or self.maximum)

    def apply_network_budget(self,value):
        if type(value) is not int or not 250_000<=value<=500_000_000:raise ValueError('Invalid measured video budget')
        self.network_ceiling=min(value,self.maximum,getattr(self.source,'maximum',self.maximum))
        # The measurement sets a ceiling, never overrides a lower congestion
        # estimate. Subsequent receiver feedback can grow within that ceiling.
        self.target_bitrate=self.target_bitrate
        return self.network_ceiling

    def encode(self, frame, force_keyframe=False):
        start = time.perf_counter()
        result = self.source.encode(frame, force_keyframe)
        self.timings.add((time.perf_counter()-start)*1000)
        payloads=result[0]
        with self.lock:self.frames.append((time.monotonic(),sum(map(len,payloads)),len(payloads)))
        return result

    def report(self):
        with self.lock:frames=list(self.frames)
        seconds=frames[-1][0]-frames[0][0] if len(frames)>1 else 0
        return {"target_bitrate_mbps":self.target_bitrate/1e6,"ceiling_mbps":self.maximum/1e6,
                'measured_ceiling_mbps':self.network_ceiling/1e6 if self.network_ceiling else None,
                "recent_payload_mbps":round(sum(f[1] for f in frames[1:])*8/seconds/1e6,3) if seconds>0 else None,
                "window_seconds":round(seconds,2),"frames":len(frames),
                "largest_frame_bytes":max((f[1] for f in frames),default=0),
                "largest_frame_packets":max((f[2] for f in frames),default=0),
                "rate_control":self.source.diagnostics() if hasattr(self.source,"diagnostics") else None}

    def pack(self, packet): return self.source.pack(packet)

    def close(self):
        if hasattr(self.source, "close"): self.source.close()
