//!PARAM cmp_mode
//!TYPE int
//!MINIMUM 0
//!MAXIMUM 8
2

//!PARAM cmp_position
//!TYPE float
//!MINIMUM 0.0
//!MAXIMUM 1.0
0.5

//!PARAM cmp_blink
//!TYPE int
//!MINIMUM 0
//!MAXIMUM 1
0

//!PARAM cmp_packing
//!TYPE int
//!MINIMUM 0
//!MAXIMUM 1
0

//!HOOK MAIN
//!BIND HOOKED
//!DESC High precision A/B comparison
//!WIDTH HOOKED.w 2 cmp_packing - / cmp_mode 0 = 1 + *
//!HEIGHT HOOKED.h 1 cmp_packing + / cmp_mode 1 = 1 + *
vec4 white_matte(vec4 v) {
    // MAIN is already premultiplied by mpv. Multiplying again darkens alpha.
    return vec4(v.rgb + vec3(1.0 - v.a), 1.0);
}
vec4 sample_a(vec2 p) {
    // Clamp inside each half so filtering never bleeds across the seam.
    vec2 pt = HOOKED_pt * vec2(2.0 - float(cmp_packing), 1.0 + float(cmp_packing));
    p = clamp(p, 0.5 * pt, vec2(1.0) - 0.5 * pt);
    return white_matte(HOOKED_tex(cmp_packing == 0 ? vec2(p.x * 0.5, p.y) : vec2(p.x, p.y * 0.5)));
}
vec4 sample_b(vec2 p) {
    vec2 pt = HOOKED_pt * vec2(2.0 - float(cmp_packing), 1.0 + float(cmp_packing));
    p = clamp(p, 0.5 * pt, vec2(1.0) - 0.5 * pt);
    return white_matte(HOOKED_tex(cmp_packing == 0 ? vec2(0.5 + p.x * 0.5, p.y) : vec2(p.x, 0.5 + p.y * 0.5)));
}
vec4 hook() {
    vec2 p = HOOKED_pos;
    if (cmp_mode == 0) {
        return p.x < 0.5 ? sample_a(vec2(p.x * 2.0, p.y))
                        : sample_b(vec2(p.x * 2.0 - 1.0, p.y));
    }
    if (cmp_mode == 1) {
        return p.y < 0.5 ? sample_a(vec2(p.x, p.y * 2.0))
                        : sample_b(vec2(p.x, p.y * 2.0 - 1.0));
    }
    vec4 a = sample_a(p);
    vec4 b = sample_b(p);
    if (cmp_mode == 2) return p.x < cmp_position ? a : b;
    if (cmp_mode == 3) return p.y < cmp_position ? a : b;
    if (cmp_mode == 4) return mix(a, b, cmp_position);
    if (cmp_mode == 5) return vec4(min(abs(a.rgb - b.rgb) * 4.0, vec3(1.0)), 1.0);
    if (cmp_mode == 6) return cmp_blink == 0 ? a : b;
    if (cmp_mode == 7) return a;
    return b;
}
