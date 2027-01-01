/// Corrects interlaced pictures on the graphics card, in the language of mpv's "user shaders". Each picture mixes two moments, one in
/// the even lines and one in the odd ones. The even lines stay; an odd one is made again from those around it, but only where it has
/// teeth: where it is unlike the lines above and below, and like the next odd ones. So what doesn't move stays sharp.
/// mpv's own filters can't be used: media_kit's libraries come without FFmpeg's, and those of the graphics card need pictures that stay in it.
const interlacedShader = '''
//!HOOK LUMA
//!HOOK CHROMA
//!BIND HOOKED
//!DESC BoxDeck TV: interlaced pictures

float teeth(float x) {
    vec4 here = HOOKED_texOff(vec2(x, 0.0));
    vec4 a = here - HOOKED_texOff(vec2(x, -1.0));
    vec4 b = here - HOOKED_texOff(vec2(x, 1.0));
    vec4 unlike = min(abs(a), abs(b)) * step(0.0, a * b);
    vec4 like = max(abs(here - HOOKED_texOff(vec2(x, -2.0))), abs(here - HOOKED_texOff(vec2(x, 2.0))));
    vec4 t = unlike - 0.5 * like;
    return max(t.x, max(t.y, t.z));
}

vec4 hook() {
    vec4 here = HOOKED_texOff(vec2(0.0));
    if (mod(floor(HOOKED_pos.y * HOOKED_size.y), 2.0) < 0.5)
        return here;
    float t = max(teeth(0.0), max(max(teeth(-1.0), teeth(1.0)), max(teeth(-2.0), teeth(2.0))));
    vec4 made = 0.5 * (HOOKED_texOff(vec2(0.0, -1.0)) + HOOKED_texOff(vec2(0.0, 1.0)));
    return mix(here, made, smoothstep(0.008, 0.03, t));
}
''';
