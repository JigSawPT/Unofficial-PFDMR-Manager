// PFDM test consumer helpers. Does not load OpenVR or register devices.
// Explicit Win32 atomic operations keep the Python producer's publication order
// identical to the upstream C# Interlocked + MemoryBarrier contract.
#include <windows.h>

extern "C" __declspec(dllexport) long long PfdmCompareExchange64(
    volatile long long* target, long long exchange, long long comparand) {
    return InterlockedCompareExchange64(target, exchange, comparand);
}
extern "C" __declspec(dllexport) long long PfdmExchange64(
    volatile long long* target, long long value) {
    return InterlockedExchange64(target, value);
}
extern "C" __declspec(dllexport) long PfdmExchange32(
    volatile long* target, long value) {
    return InterlockedExchange(target, value);
}
extern "C" __declspec(dllexport) void PfdmBarrier() {
    MemoryBarrier();
}
