"""Isolated NVENC configuration probe using generated frames, never desktop capture."""
import json
import sys
from fractions import Fraction
from pathlib import Path
import av


def probe(width, height, fps, rate, level):
    codec = av.CodecContext.create('av1_nvenc', 'w')
    codec.width, codec.height = width, height
    codec.pix_fmt = 'yuv420p'
    codec.time_base = Fraction(1, 90000)
    codec.framerate = Fraction(fps, 1)
    codec.bit_rate = rate
    codec.gop_size, codec.max_b_frames = 120, 0
    codec.options = {'preset':'p3', 'tune':'ull', 'rc':'cbr', 'zerolatency':'1',
        'delay':'0', 'rc-lookahead':'0', 'level':level, 'forced-idr':'1',
        'bufsize':str(max(64000, rate // fps)), 'maxrate':str(rate)}
    result = dict(width=width, height=height, fps=fps, bitrate=rate, level=level)
    try:
        packets = 0
        decoded = 0
        decoder = av.CodecContext.create('libdav1d', 'r')
        for i in range(3):
            frame = av.VideoFrame(width, height, 'yuv420p')
            for plane, value in zip(frame.planes, (96 + i * 16, 100, 150)):
                plane.update(bytes([value]) * plane.buffer_size)
            frame.pts, frame.time_base = i * 90000 // fps, Fraction(1, 90000)
            encoded=codec.encode(frame)
            packets += len(encoded)
            for packet in encoded:
                frames=decoder.decode(packet)
                assert all(f.width==width and f.height==height for f in frames)
                decoded+=len(frames)
        decoded+=len(decoder.decode(None))
        result.update(ok=packets == 3 and decoded==3, packets=packets, decoded=decoded)
    except Exception as error:
        result.update(ok=False, error=str(error))
    return result


if __name__ == '__main__':
    cases = [(1280,720,30,r,'3.1') for r in (4_000_000,6_000_000,8_000_000,10_000_000)]
    cases += [(1920,1080,30,r,'4.0') for r in (8_000_000,10_000_000,12_000_000)]
    cases += [(1920,1080,60,r,'4.1') for r in (12_000_000,16_000_000,20_000_000)]
    results = [probe(*case) for case in cases]
    Path(sys.argv[1]).write_text(json.dumps(results, indent=2), encoding='utf-8')
    for result in results:
        print(f"{result['width']}x{result['height']} {result['fps']} FPS "
              f"{result['bitrate']/1e6:g} Mbps level {result['level']}: {result['ok']}")
