"""Full-depth original-frame line protection for CPU and CUDA denoising."""
from image_line_mask import line_mask_graph


def protect_video_lines(width, denoise_filter=None):
    if denoise_filter is not None:
        graph = ('[0:v]split=2[vl_input][vl_reference];'
                 f'[vl_input]{denoise_filter}[vl_filtered];')
    else:
        # Raw CUDA frames and the original share the same constant frame rate.
        graph = ('[0:v]setpts=PTS-STARTPTS[vl_filtered];'
                 '[1:v:0]setpts=PTS-STARTPTS[vl_reference];')
    graph += ('[vl_reference]split=2[vl_base][linesrc];'
              '[vl_base]format=gbrp16le[vl_original];'
              '[vl_filtered]format=gbrp16le[vl_clean];')
    graph += line_mask_graph(width, pixel_format='gbrp16le')
    graph += ('[vl_original][vl_clean][inverse_line]maskedmerge,'
              'scale=out_color_matrix=bt709:out_range=tv,format=yuv444p10le[vl_out]')
    return graph
