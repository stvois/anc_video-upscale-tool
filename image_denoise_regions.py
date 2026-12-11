"""HSV-saturation / display-luma masks for selective image denoising."""
from image_line_mask import line_mask_graph

SATURATION_REGIONS = ('low', 'medium', 'high')
BRIGHTNESS_REGIONS = ('dark', 'medium', 'bright')


def validate_regions(values, allowed, label):
    if not isinstance(values, (tuple, list)) or not values:
        raise ValueError(f'{label}: 최소 한 영역을 선택하세요.')
    if any(not isinstance(value, str) or value not in allowed for value in values) or len(set(values)) != len(values):
        raise ValueError(f'{label}: 지원하지 않거나 중복된 영역입니다.')
    return tuple(value for value in allowed if value in values)


def _axis_mask(selected, names, variable, lower, upper):
    if set(selected) == set(names):
        return '1'
    # Partition of unity: adjoining selections add up without gaps or seams.
    def transition(center):
        t = f'clip(({variable}-{center-.05:.6f})/0.1,0,1)'
        return f'({t}*{t}*(3-2*{t}))'
    lo, hi = transition(lower), transition(upper)
    weights = (f'(1-{lo})', f'({lo}-{hi})', hi)
    return '(' + '+'.join(weight for name, weight in zip(names, weights) if name in selected) + ')'


def region_graph(denoise_filter, saturation_regions, brightness_regions, original_keep, protect_line_width=0):
    saturation = _axis_mask(saturation_regions, SATURATION_REGIONS, 'ld(2)', .25, .65)
    brightness = _axis_mask(brightness_regions, BRIGHTNESS_REGIONS, 'ld(3)', .25, .70)
    expression = (
        'st(0,max(r(X,Y),max(g(X,Y),b(X,Y))));'
        'st(1,min(r(X,Y),min(g(X,Y),b(X,Y))));'
        'st(2,if(gt(ld(0),0),(ld(0)-ld(1))/ld(0),0));'
        'st(3,(0.2126*r(X,Y)+0.7152*g(X,Y)+0.0722*b(X,Y))/65535);'
        f'65535*clip({saturation}*{brightness},0,1)'
    )
    keep = original_keep / 100
    start = ('[0:v]format=rgba,split=5[work][orig][masksrc][a][linesrc];' if protect_line_width else
             '[0:v]format=rgba,split=4[work][orig][masksrc][a];')
    masks = (line_mask_graph(protect_line_width) +
             "[area_mask][inverse_line]blend=all_expr='A*B/255'[mask];" if protect_line_width else
             '[area_mask]null[mask];')
    return (
        start +
        f'[work]{denoise_filter},format=rgb24[clean];'
        '[orig]format=rgb24,split=2[base][reference];'
        f"[clean][reference]blend=all_expr='A*{1-keep:.6f}+B*{keep:.6f}',format=gbrp[processed];"
        '[base]format=gbrp[base_rgb];'
        f"[masksrc]format=gbrp16le,geq=r='{expression}':g=0:b=0,"
        'extractplanes=r,setparams=range=full,format=gbrp[area_mask];' + masks +
        '[base_rgb][processed][mask]maskedmerge,format=rgb24[rgb];'
        '[a]alphaextract[alpha];[rgb][alpha]alphamerge[out]'
    )
