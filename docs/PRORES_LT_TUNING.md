# ProRes 422 LT quality tuning

2026-12-03. ProRes remains LT (`apcs`), 10-bit 4:2:2, with the existing PCM audio policy. Both upscaling paths (including precision streaming) and video denoising use the same encoder arguments.

## Settings

| UI quality | prores_ks qscale |
|---|---:|
| High (default in the GUI) | 2 |
| Balanced | 3 |
| Small | 4 |

These replace the implicit LT frame-budget mode. They do not impose a target bitrate or rescale frames. Q2 is intentionally more conservative than the FFmpeg speed recommendation of Q4 to protect fine lines and gradients. The quality menu now applies to ProRes as well.

## Provided animation samples

Read-only input: `test_2k_LT_upscaled_2x.mov` (4412 x 1892, 24 fps). Each test copies 24 existing frames without re-encoding, then encodes the same decoded frames with legacy and new settings. No AI rerun, resizing or denoising. Audio is excluded for a video-only comparison. This measures additional compression error relative to the existing ProRes, not quality relative to the original AI frame files or the DaVinci result.

| Position | Legacy MB | High MB | Reduction | High PSNR dB | High SSIM | Balanced MB |
|---|---:|---:|---:|---:|---:|---:|
| 10s | 29.67 | 18.77 | 36.7% | 64.03 | 0.999665 | 14.33 |
| 65s | 34.25 | 21.88 | 36.1% | 63.33 | 0.999634 | 16.90 |
| 120s | 34.31 | 23.53 | 31.4% | 63.11 | 0.999653 | 18.42 |

Native-resolution crops from the middle sample were inspected around hair/eyeglasses and dark clothing. No obvious line loss or new visible shadow artifacts were observed in these still crops. This is limited sample verification, not a guarantee for every frame.

All sample encodes used 4 FFmpeg threads for a consistent comparison. The application keeps its existing thread policy. Sample timing should not be interpreted as overall AI processing speed.

## Regression validation

`py -3 -m unittest test_prores_integration test_video_upscaler_core test_bitrate_integration` passed 13 tests. Integration tests render real MOV files via both video pipelines, check LT/apcs/10-bit/PCM, and compare a native 10-bit gradient with thin lines. The new high-quality gradient sample had SSIM 0.999891, retained 12 frames, and used 130,762 bytes versus 165,610 bytes with legacy LT encoding. The three quality choices produced successively smaller files.

## Limits

ProRes remains lossy. Qscale is a quality control, so noisy/complex material can still be large or exceed legacy size. Matching DaVinci file size or eliminating all compression loss is not guaranteed. No new hard bitrate limit is used. Existing user video files are not rewritten.

Reference: [FFmpeg ProRes documentation](https://www.ffmpeg.org/ffmpeg-codecs.html#ProRes).
