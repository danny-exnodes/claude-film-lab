"""Pure-torch stand-in for torch_cluster.fps (no Windows/py3.13 wheel).
Restored 2026-12-01 (#153) from the lab owner's D:/Projects/Danny/.ai3d/shims (the lab's own code), unchanged.
"""
import torch

@torch.no_grad()
def fps(src, batch=None, ratio=0.5, random_start=True, batch_size=None):
    if batch is None:
        batch = torch.zeros(src.shape[0], dtype=torch.long, device=src.device)
    out = []
    for b in torch.unique(batch).tolist():
        idx_b = torch.nonzero(batch == b, as_tuple=False).view(-1)
        p = src[idx_b].float()
        n = p.shape[0]
        k = max(1, int(round(n * ratio)))
        sel = torch.empty(k, dtype=torch.long, device=src.device)
        far = torch.randint(0, n, (1,), device=src.device).item() if random_start else 0
        dist = torch.full((n,), float("inf"), device=src.device)
        for i in range(k):
            sel[i] = far
            d = ((p - p[far]) ** 2).sum(-1)
            dist = torch.minimum(dist, d)
            far = int(torch.argmax(dist))
        out.append(idx_b[sel])
    return torch.cat(out)
