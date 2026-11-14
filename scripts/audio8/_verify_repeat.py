"""我自己的循环跑两次，是否稳定？这才是生产的验收标准（同一句话不该每句都不一样）。"""
import os
import sys

sys.path.insert(0, os.path.abspath("scripts/audio8"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
import torch
from server import Synth

TEXT = "Good evening. The rain has finally stopped, and the streets are empty again."

s = Synth("models/audio8", "cuda")
inputs = s.processor(text=[TEXT], return_tensors="pt")
di = {k: (v.cuda() if torch.is_tensor(v) else v) for k, v in inputs.items()}


def run():
    with s.lock:
        s._reset_caches()
        s._ensure_graph()
        W, logits, slow_hidden = s._prefill(di)
        sem = s._pick_semantic(logits)
        cds = s._fast_only(slow_hidden, sem)
        frames = []
        if int(sem) != s.eos:
            frames.append((sem.clone(), cds.clone()))
        step = 0
        while len(frames) < s.MAXLEN - W:
            last_sem, last_cds = frames[-1]
            s.slow_in.copy_(torch.cat((last_sem[:, None], last_cds), dim=1).unsqueeze(-1))
            s._set_pos(W + step)
            s.graph.replay()
            torch.cuda.synchronize()
            a, b = s.out_sem.clone(), s.out_codes.clone()
            step += 1
            if int(a) == s.eos:
                break
            frames.append((a, b))
        return torch.stack([c for _, c in frames], dim=2)


a = run()
b = run()
c = run()
print("run1 frames", a.shape[2], "run2", b.shape[2], "run3", c.shape[2])
print("1==2", torch.equal(a, b), " 2==3", torch.equal(b, c))
if not torch.equal(a, b):
    n = min(a.shape[2], b.shape[2])
    d = (a[:, :, :n] != b[:, :, :n]).nonzero()
    print("first diff 1v2:", d[0].tolist() if len(d) else None)
