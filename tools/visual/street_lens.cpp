// CityNav display camera. Z is distance along the optical axis in meters.
// X,Z span the street, Y points up. All color arithmetic here is display referred.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>
#ifdef _OPENMP
#include <omp.h>
#endif

namespace {
constexpr float pi = 3.14159265f;
float sat(float x) {
    return std::clamp(x, 0.f, 1.f);
}
float sq(float x) {
    return x * x;
}
float smooth(float x) {
    x = sat(x);
    return x * x * (3 - 2 * x);
}

struct Color {
    float r, g, b;
    Color operator+(Color o) const { return {r + o.r, g + o.g, b + o.b}; }
    Color operator*(float k) const { return {r * k, g * k, b * k}; }
    float gray() const { return .25f * r + .625f * g + .125f * b; }
};
Color mix(Color a, Color b, float x) {
    return a * (1 - x) + b * x;
}
struct Pixel {
    uint8_t b, g, r, a;
    Color read() const { return {float(r), float(g), float(b)}; }
    static uint8_t byte(float n) { return uint8_t(std::clamp(n + .5f, 0.f, 255.f)); }
    void write(Color q) { *this = {byte(q.b), byte(q.g), byte(q.r), 255}; }
};

struct Params {
    float x, y, z, fx, fz, cp, sp, focal, farZ, time;
    Color air;
    float bloom, wet, snow, rain, sunset, native;
};
static_assert(sizeof(Params) == 19 * sizeof(float));
struct Tone {
    Color base;
    float chroma;
};

// The atmosphere, reflection, sky and glare buffers all use the depth grid.
// Compute the shared four sample positions and weights only once per RGB pixel.
struct Footprint {
    int ix, iy, w, k;
    float u, v;

    Footprint(int width, int height, float x, float y)
        : ix(std::clamp(int(x), 0, width - 2)), iy(std::clamp(int(y), 0, height - 2)),
          w(width), k(iy * width + ix), u(sat(x - ix)), v(sat(y - iy)) {}

    template <class T> T sample(const std::vector<T>& grid) const {
        const auto* q = grid.data() + k;
        return (q[0] * (1 - u) + q[1] * u) * (1 - v) + (q[w] * (1 - u) + q[w + 1] * u) * v;
    }
};

struct View {
    const Pixel* pixels;
    const float* depth;
    const uint8_t* sky;
    const Tone* lut;
    const float* opacity;
    const Params& p;
    int w, h, dw, dh;

    float z(int x, int y) const {
        float d = depth[std::clamp(y, 0, dh - 1) * dw + std::clamp(x, 0, dw - 1)];
        return d > 0 && std::isfinite(d) ? d : p.farZ;
    }
    float sample(float x, float y) const { return z(int(x * dw / w), int(y * dh / h)); }
    Color grade(Color src) const {
        float lum = src.gray();
        const auto& t = lut[int(lum)];
        return t.base + Color{src.r - lum, src.g - lum, src.b - lum} * t.chroma;
    }
    // Align the bright sector of the HDR to a fixed world azimuth. Foreground
    // geometry always wins the depth test, including branches above the skyline.
    Color environment(float u, float v) const {
        float f = p.cp - v * p.sp, up = p.sp + v * p.cp;
        float a = std::atan2(p.fz * f + p.fx * u, p.fx * f - p.fz * u);
        float elevation = std::atan2(up, std::sqrt(f * f + u * u));
        float sun = p.native ? -.5934f : .2793f;
        int x = int(2048 * (1.60f + (a - sun) / (2 * pi))) % 2048;
        int y = std::clamp(int(512 - elevation * 1024 / pi), 0, 511);
        const auto* tex = sky + 3 * (2048 * y + x);
        Color c{float(tex[0]), float(tex[1]), float(tex[2])};
        if (p.sunset) {
            float dist = 2 * (1 - std::cos(a - sun)) + sq(elevation - .115f);
            c = mix(c, {255, 163, 48}, .67f / (1 + dist * 18));
            c = mix(c, {255, 248, 206}, sat(.24f / (1 + dist * 300) + smooth((.00042f - dist) * 7000)));
        }
        return c;
    }
    // Joint upsampling at silhouettes. Use the full resolution camera to
    // distinguish foreground hair, leaves, etc. from the atmosphere behind.
    void edge(const Footprint& cell, Color pixel, float gx, float gy, float& fog, float& skyMask,
              const std::vector<float>& air, const std::vector<float>& background) const {
        int ix = cell.ix, iy = cell.iy, k = cell.k;
        auto delta = [&](int q) {
            return std::abs(air[k] - air[q]) + std::abs(background[k] - background[q]);
        };
        if (delta(k + 1) + delta(k + dw) + delta(k + dw + 1) < .12f) return;
        float total = 0, a = 0, b = 0;
        for (int j = iy; j <= iy + 1; j++)
            for (int i = ix; i <= ix + 1; i++) {
                int y = int((j + .5f) * h / dh), x = int((i + .5f) * w / dw);
                Color s = pixels[y * w + x].read();
                float colorDiff = sq(s.r - pixel.r) + sq(s.g - pixel.g) + sq(s.b - pixel.b);
                float weight = (1.15f - std::abs(gx - i)) * (1.15f - std::abs(gy - j)) / (240 + colorDiff);
                if (weight <= 0) continue;
                total += weight;
                a += air[j * dw + i] * weight;
                b += background[j * dw + i] * weight;
            }
        if (total > 0) {
            fog = a / total;
            skyMask = b / total;
        }
    }
    // A horizontal surface has nearly constant camera-relative world height
    // across adjacent depth rows. Reject silhouettes, vertical walls and feet.
    float horizontal(int x, int y, float d) const {
        if (y < 1 || d > 39) return 0;
        float step = p.cp * h / (p.focal * dh);
        float down = (y + .5f - .5f * dh) * step - p.sp;
        if (down * d < .26f) return 0;
        float a = z(x, y - 1), b = z(x, y + 1);
        float slope = std::abs((down - step) * a - (down + step) * b) / (2 * d * step + .0001f);
        float edge = std::abs(z(x - 1, y) - z(x + 1, y)) / d;
        return smooth((.6f - slope) * 2.7f) * sat(1 - edge * 7);
    }
    // March the reflected ray in screen space. Interpolate reciprocal depth.
    // Misses leave the underlying UE material and its own reflections visible.
    Color reflection(float x, float y, float d, float wet) const {
        float u = (x - w * .5f) / p.focal, v = (h * .5f - y) / p.focal;
        float down = -p.sp - v * p.cp, rz = 1 + 2 * down * p.sp;
        if (rz < .25f || down < .02f) return {};
        float dx = p.focal * u * (1 / rz - 1), dy = p.focal * (v - (v + 2 * down * p.cp) / rz);
        if (dy > -4) return {};
        float last = .0f;
        for (int i = 1; i <= 16; i++) {
            float t = i * .061f;
            float sx = x + dx * t, sy = y + dy * t;
            if (sx < 0 || sx >= w || sy < 0 || sy >= h) break;
            if (sample(sx, sy) < d / (1 - t)) {
                for (int j = 0; j < 3; j++) {
                    float mid = (last + t) * .5f;
                    if (sample(x + dx * mid, y + dy * mid) < d / (1 - mid))
                        t = mid;
                    else
                        last = mid;
                }
                sx = x + dx * t;
                sy = y + dy * t;
                if (sample(sx, sy) < .96f * d || t < .027f) break;
                // A small roughness footprint breaks up the reflection,
                // following the ground rather than the display pixels.
                int ix = int(sx), iy = int(sy);
                Color ray = pixels[iy * w + ix].read();
                if (iy > 1 && iy + 2 < h)
                    ray = ray * .5f +
                          (pixels[(iy - 2) * w + ix].read() + pixels[(iy + 2) * w + ix].read()) * .25f;
                float fresnel = .16f + .55f * sq(1 - down);
                float edge = smooth(sy / 40) * smooth((1 - t) * 7);
                // Premultiply with confidence. Fade missed or grazing samples into the material.
                return grade(ray) * (wet * fresnel * edge);
            }
            last = t;
        }
        return {};
    }
};

uint32_t hash32(uint32_t x) {
    x ^= x >> 16;
    x *= 0x7feb352d;
    x ^= x >> 15;
    x *= 0x846ca68b;
    return x ^ (x >> 16);
}
float rand01(uint32_t i) {
    return (hash32(i) >> 8) * (1.f / 16777216.f);
}
float noise(float x, float y) {
    int i = int(std::floor(x)), j = int(std::floor(y));
    float u = smooth(x - i), v = smooth(y - j);
    uint32_t a = uint32_t(i) + uint32_t(j) * 673u;
    return (1 - v) * ((1 - u) * rand01(a) + u * rand01(a + 1)) +
           v * ((1 - u) * rand01(a + 673) + u * rand01(a + 674));
}

// Seeded world-space precipitation. Wrapping is relative to the eye only
// at the outer boundary of the volume. No history or wall time is involved.
void precipitation(const View& view, Pixel* out, uint32_t seed) {
    const auto& p = view.p;
    const bool snow = p.snow > 0;
    int count = int(8100 * p.snow + 7200 * p.rain);
    auto wrap = [](float v, float period) { return v - period * std::floor(v / period + .5f); };
    for (int i = 0; i < count; i++) {
        uint32_t n = seed + 4 * i;
        float size = rand01(n + 3);
        float x = wrap(rand01(n) * 30 - p.x + p.time * (snow ? .57f : 2.f), 30);
        float y = wrap(rand01(n + 1) * 14 - p.y - p.time * (snow ? 1.22f : 9.4f), 14);
        float z = wrap(rand01(n + 2) * 30 - p.z + p.time * .24f, 30);
        float f = x * p.fx + z * p.fz, d = f * p.cp + y * p.sp;
        if (d < .65f || d > 14) continue;
        float scale = p.focal / d;
        float u = view.w * .5f + (z * p.fx - x * p.fz) * scale,
              v = view.h * .5f - (y * p.cp - f * p.sp) * scale;
        if (u < 0 || u >= view.w || v < 0 || v >= view.h || d >= view.sample(u, v)) continue;
        float radius = snow ? std::clamp(scale * (.011f + .021f * size), .66f, 4.2f) : .48f + .42f * size;
        float length = snow ? 0 : std::min(32.f, scale * (.058f + .073f * size));
        float drift = snow ? 0 : length * (-.24f * p.fz - .14f * p.fx);
        float alpha =
            sat((14 - d) / 5) * sat((d - .65f) * 1.8f) * (snow ? .84f : .47f) * (.55f + .45f * size);
        Color color = snow ? Color{247, 251, 255} : Color{156, 196, 220};
        for (int yy = std::max(0, int(v - radius)); yy <= std::min(view.h - 1, int(v + length + radius));
             yy++) {
            float t = length > 0 ? sat((yy + .5f - v) / length) : 0;
            float cx = u + t * drift;
            for (int xx = std::max(0, int(cx - radius)); xx <= std::min(view.w - 1, int(cx + radius)); xx++) {
                float distance = std::sqrt(sq(xx + .5f - cx) + sq(yy + .5f - v - length * t));
                float coverage = sat(radius + .5f - distance);
                if (coverage > 0 && d < view.sample(xx + .5f, yy + .5f)) {
                    auto& pixel = out[yy * view.w + xx];
                    pixel.write(mix(pixel.read(), color, alpha * coverage));
                }
            }
        }
    }
}
} // namespace

extern "C" void citynav_render(const Pixel* src, const float* depth, const uint8_t* sky, const Tone* lut,
                               const float* opacity, const Params* parameters, Pixel* dst, int w, int h,
                               int dw, int dh, uint32_t seed) {
    const auto& p = *parameters;
    View view{src, depth, sky, lut, opacity, p, w, h, dw, dh};
    std::vector<float> ground(dw * dh), fog(dw * dh), backdrop(dw * dh);
    std::vector<Color> bright(dw * dh), blur(dw * dh), glow(dw * dh);
    bool wetRoad = p.wet && !p.native;
    std::vector<Color> bounce(wetRoad ? dw * dh : 0), env(dw * dh);
#ifdef _OPENMP
    const int threads = std::min({12, omp_get_max_threads(), omp_get_num_procs()});
#pragma omp parallel num_threads(threads)
#endif
    {
#pragma omp for schedule(static, 4)
        for (int j = 0; j < dh; j++)
            for (int i = 0; i < dw; i++) {
                int k = j * dw + i;
                float d = view.z(i, j);
                float v = (.5f - (j + .5f) / dh) * h / p.focal;
                bool skyPixel = d >= p.farZ && p.sp + v * p.cp > 0;
                backdrop[k] = skyPixel;
                fog[k] = opacity[int(std::min(1600.f, d * 10))];
                float u = ((i + .5f) / dw - .5f) * w / p.focal;
                if (p.sp + v * p.cp > -.05f) env[k] = view.environment(u, v);
                float horizontal = (wetRoad || p.snow) ? view.horizontal(i, j, d) : 0.f;
                if (horizontal > 0) {
                    float f = p.cp - v * p.sp;
                    float x = p.x + d * (p.fx * f - p.fz * u), z = p.z + d * (p.fz * f + p.fx * u);
                    float patch = noise(x * 1.5f, z * 1.5f) * .75f + noise(x * 8, z * 8) * .25f;
                    ground[k] = horizontal * (.36f + .64f * smooth((patch - .23f) * 2.4f));
                    if (wetRoad && ground[k] > .01f) {
                        float sx = (i + .5f) * w / dw, sy = (j + .5f) * h / dh;
                        bounce[k] = view.reflection(sx, sy, d, p.wet * ground[k]);
                    }
                }
                // Bright pass, before atmospheric scattering. Include subpixel lights.
                Color sum{};
                int x0 = i * w / dw, x1 = (i + 1) * w / dw, y0 = j * h / dh, y1 = (j + 1) * h / dh;
                for (int y = y0; y < y1; y++)
                    for (int x = x0; x < x1; x++) {
                        Color c = src[y * w + x].read();
                        float weight = sat((c.gray() - 113) / 105);
                        sum = sum + c * weight;
                    }
                bright[k] = sum * (1.f / ((x1 - x0) * (y1 - y0)));
            }
        // Separable glare, normalized so uniform surfaces do not grow brighter at edges.
        for (int pass = 0; pass < 2; pass++) {
            const auto& in = pass ? blur : bright;
            auto& out = pass ? glow : blur;
#pragma omp for schedule(static, 4)
            for (int j = 0; j < dh; j++)
                for (int i = 0; i < dw; i++) {
                    Color c{};
                    for (int t = -6; t <= 6; t++) {
                        int idx = pass ? std::clamp(j + t, 0, dh - 1) * dw + i
                                       : j * dw + std::clamp(i + t, 0, dw - 1);
                        c = c + in[idx] * ((7 - std::abs(t)) / 49.f);
                    }
                    out[j * dw + i] = c;
                }
        }
#pragma omp for schedule(static, 4)
        for (int y = 0; y < h; y++)
            for (int x = 0; x < w; x++) {
                int k = y * w + x;
                float gx = (x + .5f) * dw / w - .5f, gy = (y + .5f) * dh / h - .5f;
                Color c = src[k].read();
                Color color = view.grade(c);
                Footprint cell(dw, dh, gx, gy);
                float haze = cell.sample(fog);
                float skyWeight = cell.sample(backdrop);
                view.edge(cell, c, gx, gy, haze, skyWeight, fog, backdrop);
                // Keep the glare of lamps visible through the night air.
                if (p.bloom > .2f) haze *= 1 - .74f * smooth((c.gray() - 110) / 100);
                if (skyWeight > 0) {
                    float a = smooth((skyWeight - .32f) * 1.55f);
                    color = mix(color, cell.sample(env), a);
                    haze *= 1 - a * (1 - (p.sunset ? .18f : .07f));
                }
                if (wetRoad || p.snow) {
                    float flat = cell.sample(ground);
                    if (p.snow) {
                        float cover = flat * (.66f + .15f * sat(c.gray() / 145));
                        color = mix(color, Color{187, 202, 225} + c * .11f, cover);
                    } else if (flat > .01f) {
                        // Leave grass diffuse. Native roads already have ray-traced reflections.
                        float wet = sat(1 - (c.g - c.r - 2) * .061f);
                        Color ray = cell.sample(bounce) * .55f +
                                    (Footprint(dw, dh, gx, gy - 1.25f).sample(bounce) +
                                     Footprint(dw, dh, gx, gy + 1.25f).sample(bounce)) *
                                        .225f;
                        color = color * (1 - .27f * p.wet * flat * wet) + ray * (.56f * wet);
                    }
                }
                color = mix(color, p.air, haze);
                Color glare = cell.sample(glow);
                float mask = 1 - sat(color.gray() * .0037f);
                color = color + glare * (mask * p.bloom);
                float radius = sq((x + .5f) / w - .5f) + sq((y + .5f) / h - .5f);
                dst[k].write(color * (1 - .32f * radius));
            }
    }
    if (p.rain || p.snow) precipitation(view, dst, seed);
}
