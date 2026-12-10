/* Deterministic observer register samples for the NX769J key wiring. */
#include <assert.h>
#include <stdio.h>
#include "../ShengSpmiKeys.h"

int main(void) {
  uint32_t core[0x3000 / 4] = {0}, obs[0x8000 / 4] = {0};
  struct sk_arbiter bus = {core, obs, 0};
  struct sk_keys keys;
  struct sk_filter filter = {0};
  uint8_t pressed;
  core[0] = 0x70000000;
  core[SK_FEATURES / 4] = 32;
  core[SK_APID_MAP / 4 + 9] = SK_PPID_PON << 8;
  core[SK_APID_MAP / 4 + 21] = SK_PPID_GPIO6 << 8;
  assert(sk_open(&bus, &keys) == 0 && keys.pon == 9 && keys.gpio == 21);
  uint32_t *pon = obs + 9 * SK_OBS_APID_STRIDE / 4;
  uint32_t *gpio = obs + 21 * SK_OBS_APID_STRIDE / 4;
  pon[SK_STATUS / 4] = gpio[SK_STATUS / 4] = SK_STATUS_DONE;
  for (unsigned mask = 0; mask < 8; ++mask) {
    pon[SK_RDATA0 / 4] = ((mask & SK_KEY_POWER) ? 128 : 0) | ((mask & SK_KEY_VOLDOWN) ? 64 : 0);
    gpio[SK_RDATA0 / 4] = !(mask & SK_KEY_VOLUP);
    assert(sk_sample(&bus, &keys, &pressed) == 0 && pressed == mask);
    assert(pon[SK_CMD / 4] == 0x08000100 && gpio[SK_CMD / 4] == 0x08000100);
  }
  assert(sk_step(&filter, SK_KEY_POWER, 25, 7) == 0);
  assert(sk_step(&filter, SK_KEY_POWER, 25, 7) == SK_KEY_POWER);
  for (unsigned i = 0; i < 100; ++i) assert(sk_step(&filter, SK_KEY_POWER, 25, 7) == 0);
  assert(sk_step(&filter, 0, 25, 7) == 0 && sk_step(&filter, 0, 25, 7) == 0);
  assert(sk_step(&filter, SK_KEY_POWER, 25, 7) == 0);
  assert(sk_step(&filter, SK_KEY_POWER, 25, 7) == SK_KEY_POWER);
  pon[SK_STATUS / 4] = SK_STATUS_DONE | 2;
  assert(sk_sample(&bus, &keys, &pressed) != 0 && pressed == 0);
  puts("PASS: APID discovery, eight PMIC key combinations, observer read opcode, power press/release/confirm, channel error");
}
