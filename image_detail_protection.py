"""Selective line/soft-shading restoration after spatial image denoising.

Two denoised references are used, rather than mixing the raw noisy input back
everywhere. Signed low-frequency differences restore broad shading; a softened
edge mask restores fine lines. Intermediate arithmetic is planar 16-bit RGB.
"""


def protection_graph(strong_filter: str, mild_filter: str, level: int, original_keep: int) -> str:
    amount = level / 100
    keep = original_keep / 100
    return (
        '[0:v]format=rgba,split=4[work][gentle][orig][a];'
        f'[work]{strong_filter},format=gbrp16le,split=2[strong][sb];'
        f'[gentle]{mild_filter},format=gbrp16le,split=3[mild][mb][edge];'
        '[sb]gblur=sigma=2:steps=2[smooth_strong];'
        '[mb]gblur=sigma=2:steps=2[smooth_mild];'
        "[smooth_mild][smooth_strong]blend=all_expr='clip(A-B+32768,0,65535)'[low_delta];"
        f"[strong][low_delta]blend=all_expr='clip(A+(B-32768)*{amount * .85:.6f},0,65535)'[base];"
        '[edge]scale=in_range=full:out_range=full,format=gray16le,setparams=range=full,'
        'gblur=sigma=0.6:steps=2,sobel=scale=0.5,'
        f"lut=y='clip((val-257)*85.0,0,65535)*{amount:.6f}',"
        'dilation,gblur=sigma=0.6:steps=2,setparams=range=full,format=gbrp16le[mask];'
        '[base][mild][mask]maskedmerge,format=rgb24[clean];'
        '[orig]format=rgb24[original];'
        f"[clean][original]blend=all_expr='A*{1-keep:.6f}+B*{keep:.6f}'[rgb];"
        '[a]alphaextract[alpha];[rgb][alpha]alphamerge[out]'
    )
