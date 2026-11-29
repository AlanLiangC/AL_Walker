#include <stddef.h>
#include <stdint.h>

void citynav_haze(uint8_t *rgb, const float *depth, size_t pixels,
                  const uint16_t *opacity, const uint16_t *tint_product)
{
    for (size_t pixel = 0; pixel < pixels; ++pixel) {
        const float distance = depth[pixel];
        const unsigned bin = distance < 0.0f ? 0 :
                             distance < 160.0f ? (unsigned)(distance * 4.0f) : 640;
        const unsigned through = 256 - opacity[bin];
        const uint16_t *tint = tint_product + bin * 3;
        uint8_t *color = rgb + pixel * 3;
        color[0] = (uint8_t)((color[0] * through + tint[0]) >> 8);
        color[1] = (uint8_t)((color[1] * through + tint[1]) >> 8);
        color[2] = (uint8_t)((color[2] * through + tint[2]) >> 8);
    }
}
