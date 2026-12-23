#ifndef PFDM_CONTROLLER_STATE_H
#define PFDM_CONTROLLER_STATE_H
#include <stdint.h>
#include <string.h>

/* Firmware 190 ring state: the owned input prefix is 20 bytes. The 24-byte
 * ring stride also contains a trailing field that input publication preserves.
 * RawButton and RawTouch are separate SDK masks, not GSXR output masks. */
#if defined(__cplusplus)
static_assert(sizeof(float) == 4, "32-bit controller axes required");
#else
_Static_assert(sizeof(float) == 4, "32-bit controller axes required");
#endif

static inline void pfdm_store_u32le(unsigned char *out, uint32_t value) {
  for (unsigned n = 0; n < 4; ++n) out[n] = (unsigned char)(value >> (8 * n));
}

static inline void pfdm_store_float32le(unsigned char *out, float value) {
  uint32_t bits;
  memcpy(&bits, &value, sizeof bits);
  pfdm_store_u32le(out, bits);
}

static inline void pfdm_controller_state(unsigned char *out, unsigned side,
                                         uint32_t buttons, float trigger,
                                         float stick_x, float stick_y,
                                         uint32_t explicit_touches) {
  const uint32_t trigger_bit = side ? 128u : 64u;
  const uint32_t stick_bit = side ? 2048u : 1024u;
  uint32_t touches = explicit_touches | (buttons & 15u);
  if (trigger >= .5f) buttons |= trigger_bit;
  if (trigger > 0.f) touches |= trigger_bit;
  if (stick_x != 0.f || stick_y != 0.f || (buttons & stick_bit)) touches |= stick_bit;
  pfdm_store_u32le(out, buttons);
  pfdm_store_u32le(out + 4, touches);
  pfdm_store_float32le(out + 8, trigger);
  pfdm_store_float32le(out + 12, stick_x);
  pfdm_store_float32le(out + 16, stick_y);
}
#endif
