"""Pure-torch stand-in for flash_attn.modules.mha.MHA (cross-attention path only, as used by UniRig skin).
Parameter names/layout follow flash-attn 2.x: Wq, Wkv (k then v, each h*d), out_proj.
Restored 2026-12-01 (#153) from the lab owner's D:/Projects/Danny/.ai3d/shims (the lab's own code), unchanged.
"""
import torch
import torch.nn as nn
import torch.nn.functional as F

class MHA(nn.Module):
    def __init__(self, embed_dim, num_heads, cross_attn=False, qkv_proj_bias=True, out_proj_bias=True,
                 dropout=0.0, softmax_scale=None, causal=False, **kw):
        super().__init__()
        self.embed_dim, self.num_heads, self.cross_attn = embed_dim, num_heads, cross_attn
        self.head_dim = embed_dim // num_heads
        self.softmax_scale, self.causal = softmax_scale, causal
        if cross_attn:
            self.Wq = nn.Linear(embed_dim, embed_dim, bias=qkv_proj_bias)
            self.Wkv = nn.Linear(embed_dim, 2 * embed_dim, bias=qkv_proj_bias)
        else:
            self.Wqkv = nn.Linear(embed_dim, 3 * embed_dim, bias=qkv_proj_bias)
        self.out_proj = nn.Linear(embed_dim, embed_dim, bias=out_proj_bias)

    def forward(self, x, x_kv=None, **kw):
        h, d = self.num_heads, self.head_dim
        if self.cross_attn:
            x_kv = x if x_kv is None else x_kv
            q = self.Wq(x).unflatten(-1, (h, d))
            kv = self.Wkv(x_kv).unflatten(-1, (2, h, d))
            k, v = kv[..., 0, :, :], kv[..., 1, :, :]
        else:
            qkv = self.Wqkv(x).unflatten(-1, (3, h, d))
            q, k, v = qkv[..., 0, :, :], qkv[..., 1, :, :], qkv[..., 2, :, :]
        # (b, s, h, d) -> (b, h, s, d)
        o = F.scaled_dot_product_attention(q.transpose(-3, -2), k.transpose(-3, -2), v.transpose(-3, -2),
                                           is_causal=self.causal, scale=self.softmax_scale)
        o = o.transpose(-3, -2).flatten(-2)
        return self.out_proj(o)
