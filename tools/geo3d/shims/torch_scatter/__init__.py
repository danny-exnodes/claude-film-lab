"""Pure-torch stand-in for torch_scatter (no Windows/py3.13 wheel). Only what Sonata/X-Part use.
Restored 2026-12-01 (#153) from the lab owner's D:/Projects/Danny/.ai3d/shims (the lab's own code), unchanged.
"""
import torch

def _seg_index(indptr, n):
    lengths = (indptr[1:] - indptr[:-1]).long()
    return torch.repeat_interleave(torch.arange(lengths.numel(), device=indptr.device), lengths), lengths

def segment_csr(src, indptr, out=None, reduce="sum"):
    indptr = indptr.long()
    if indptr.dim() > 1:
        indptr = indptr.view(-1)
    idx, lengths = _seg_index(indptr, src.shape[0])
    nseg = lengths.numel()
    shape = (nseg,) + tuple(src.shape[1:])
    res = torch.zeros(shape, dtype=src.dtype, device=src.device)
    idx_e = idx.view(-1, *([1] * (src.dim() - 1))).expand_as(src[: idx.numel()])
    r = {"sum": "sum", "add": "sum", "mean": "mean", "max": "amax", "min": "amin"}[reduce]
    res = res.scatter_reduce(0, idx_e, src[: idx.numel()], reduce=r, include_self=False)
    return res

def scatter(src, index, dim=0, out=None, dim_size=None, reduce="sum"):
    if dim < 0:
        dim = src.dim() + dim
    if dim_size is None:
        dim_size = int(index.max()) + 1 if index.numel() else 0
    shape = list(src.shape); shape[dim] = dim_size
    res = torch.zeros(shape, dtype=src.dtype, device=src.device)
    if index.dim() < src.dim():
        view = [1] * src.dim(); view[dim] = -1
        index = index.view(view).expand_as(src)
    r = {"sum": "sum", "add": "sum", "mean": "mean", "max": "amax", "min": "amin"}[reduce]
    return res.scatter_reduce(dim, index, src, reduce=r, include_self=False)

def scatter_mean(src, index, dim=0, out=None, dim_size=None):
    return scatter(src, index, dim, out, dim_size, "mean")

def scatter_max(src, index, dim=0, out=None, dim_size=None):
    return scatter(src, index, dim, out, dim_size, "max"), None

def scatter_sum(src, index, dim=0, out=None, dim_size=None):
    return scatter(src, index, dim, out, dim_size, "sum")
