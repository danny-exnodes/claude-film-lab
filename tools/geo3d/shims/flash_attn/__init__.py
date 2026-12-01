"""Pure-torch stand-in for flash_attn varlen qkv-packed attention (no Windows wheel).
Groups sequences of equal length and runs torch SDPA (memory-efficient kernel).
Restored 2026-12-01 (#153) from the lab owner's D:/Projects/Danny/.ai3d/shims (the lab's own code), unchanged.
"""
import torch
import torch.nn.functional as F

__version__ = "shim"

def flash_attn_varlen_qkvpacked_func(qkv, cu_seqlens, max_seqlen=None, dropout_p=0.0,
                                     softmax_scale=None, causal=False, **kw):
    # qkv: (Ntot, 3, H, D)
    N, _, H, D = qkv.shape
    cu = cu_seqlens.long().tolist()
    lens = [cu[i + 1] - cu[i] for i in range(len(cu) - 1)]
    out = torch.empty((N, H, D), dtype=qkv.dtype, device=qkv.device)
    # fast path: consecutive runs of equal length
    i = 0
    while i < len(lens):
        L = lens[i]; j = i
        while j < len(lens) and lens[j] == L:
            j += 1
        s, e = cu[i], cu[j]
        if L > 0:
            x = qkv[s:e].reshape(j - i, L, 3, H, D).permute(2, 0, 3, 1, 4)  # 3,B,H,L,D
            q, k, v = x[0], x[1], x[2]
            o = F.scaled_dot_product_attention(q, k, v, dropout_p=0.0, is_causal=causal,
                                               scale=softmax_scale)
            out[s:e] = o.permute(0, 2, 1, 3).reshape(e - s, H, D)
        i = j
    return out
