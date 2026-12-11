"""Width-aware, directional thin-stroke masks. No sharpening or image redraw."""
import math


def line_mask_graph(width: int, source='linesrc', output='inverse_line', pixel_format='gbrp') -> str:
    """Protect narrow bright/dark ridges that continue along a tangent.

    Opposing samples reject one-sided edges/broad shading. Five tangent samples
    reject isolated specks. Width is an original-image pixel search scale, not
    semantic segmentation or a guaranteed measurement of every curved stroke.
    """
    # Search both pixel-centered odd and half-pixel-centered even strokes.
    # This keeps narrower strokes protected when the chosen width increases.
    searches = [(width if width % 2 else width-1, 0),
                (width if width % 2 == 0 else width-1, .5)]
    searches = [(size, offset) for size, offset in searches if size > 0]
    length, half = 2, 1
    names = ''.join(f'[line_in{i}]' for i in range(8))
    parts = [f'[{source}]scale=out_color_matrix=bt709:out_range=full,format=gray16le,'
             f'setparams=range=full,gblur=sigma=0.35:steps=1,split=8{names};']
    for index in range(8):
        angle = index * math.pi / 8
        nx, ny = math.cos(angle), math.sin(angle)
        tx, ty = -ny, nx
        ridge = ''
        for search_index, (size, offset) in enumerate(searches):
            radius = (size + 1) / 2
            center = f'lum(X+{nx*offset:.6f},Y+{ny*offset:.6f})'
            plus = f'lum(X+{nx*(offset+radius):.6f},Y+{ny*(offset+radius):.6f})'
            minus = f'lum(X+{nx*(offset-radius):.6f},Y+{ny*(offset-radius):.6f})'
            ridge += (f'st(0,{center});st(1,{plus});st(2,{minus});'
                      f'st({3+search_index},max(min(ld(1)-ld(0),ld(2)-ld(0)),'
                      'min(ld(0)-ld(1),ld(0)-ld(2))));')
        response = 'max(ld(3),ld(4))' if len(searches) == 2 else 'ld(3)'
        ridge += f'65535*clip(({response}-514)/771,0,1)'
        taps = ['lum(X,Y)'] + [f'lum(X+{tx*distance:.6f},Y+{ty*distance:.6f})'
                              for distance in (-length, -half, half, length)]
        coherent = taps[0]
        for tap in taps[1:]:
            coherent = f'min({coherent},{tap})'
        parts.append(f"[line_in{index}]geq=lum='{ridge}',geq=lum='{coherent}'[stroke{index}];")
    current = 'stroke0'
    for index in range(1,8):
        label = f'stroke_max{index}'
        parts.append(f"[{current}][stroke{index}]blend=all_expr='max(A,B)'[{label}];")
        current = label
    grow = 'dilation,' * math.ceil(width / 2)
    parts.append(f"[{current}]{grow}gblur=sigma=0.35:steps=1,lut=y='65535-val',"
                 f'setparams=range=full,format={pixel_format}[{output}];')
    return ''.join(parts)
