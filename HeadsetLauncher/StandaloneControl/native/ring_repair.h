// Controller pose slots of the system tracking ring (firmware 190/191), readable from C and C++.
//
// Each slot starts with four words: sample size, capacity, index of the oldest sample and index after the
// newest. A full slot keeps newest - oldest == capacity. When two processes write the same slot at once (our
// helper and the system's own controller writer), one increment of the oldest index can be lost; from then on
// the difference only grows and the library's pose reader spins forever, in every process, until a reboot.
// Seen with keys 1 and 2 at 39 849 and 39 693 with capacity 128.
//
// The slots hang off a libc++ unordered_map<int, unique_ptr<...>> at ring + 0x28 (the lookup in
// deovr_physical.cpp); this walks its node list with the same layout instead of needing C++.
#ifndef PFDM_RING_REPAIR_H
#define PFDM_RING_REPAIR_H
#include <stddef.h>

#define PFDM_POSE_SAMPLE_SIZE 280u

static unsigned char *pfdm_ring_slot(unsigned char *ring, int key) {
  if (!ring || !(ring[0x50] & 1))
    return NULL;
  unsigned char *node = *(unsigned char **)(ring + 0x28 + 16);
  for (int guard = 0; node && guard < 64; guard++, node = *(unsigned char **)node) {
    if (*(int *)(node + 16) != key)
      continue;
    unsigned char *holder = *(unsigned char **)(node + 24);
    return holder ? *(unsigned char **)(holder + 8) : NULL;
  }
  return NULL;
}

// 1 when the slot of this controller (0 left, 1 right) was repaired, 0 when it was healthy, -1 when absent.
static int pfdm_repair_pose_slot(unsigned char *ring, int side) {
  unsigned char *data = pfdm_ring_slot(ring, side + 1);
  if (!data || *(unsigned *)data != PFDM_POSE_SAMPLE_SIZE)
    return -1;
  unsigned capacity = __atomic_load_n((unsigned *)(data + 4), __ATOMIC_ACQUIRE);
  if (!capacity || capacity > 4096)
    return 0;
  for (int attempt = 0; attempt < 3; attempt++) {
    unsigned oldest1 = __atomic_load_n((unsigned *)(data + 8), __ATOMIC_ACQUIRE);
    unsigned next = __atomic_load_n((unsigned *)(data + 12), __ATOMIC_ACQUIRE);
    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    unsigned oldest2 = __atomic_load_n((unsigned *)(data + 8), __ATOMIC_ACQUIRE);
    if (oldest1 != oldest2)
      continue;
    unsigned span = next - oldest1;
    if (span <= capacity || span > 0x80000000u)
      return 0;
    unsigned target = next - capacity;
    if (target - oldest1 == 0 || target - oldest1 > 0x80000000u)
      return 0;
    if (__atomic_compare_exchange_n((unsigned *)(data + 8), &oldest1, target,
                                    0, __ATOMIC_RELEASE, __ATOMIC_RELAXED))
      return 1;
  }
  return 0;
}
#endif
