// Driver-side IPC consumer for the HIDMaestroVR section (issue #32).
//
// Mirrors the two-phase worker shape of driver.c SharedInputWorkerProc:
// phase 1 polls OpenEvent/OpenFileMapping until the consumer has created
// the kernel objects, gated by a stop event; phase 2 waits on the input
// event and snapshots the latest frame under the 4-retry seqlock read of
// driver.c ReadSharedInput. Wait/recycle constants are re-derived for the
// SteamVR tick (90-144 Hz) rather than copied from the 250 Hz HID values.

#pragma once

#include <windows.h>

#include <atomic>
#include <mutex>
#include <thread>

#include "vr_protocol.h"

class HmVrTransport
{
public:
    ~HmVrTransport();

    void Start();
    void Stop();

    // True when a consumer process is live: consumerPid is set, the
    // process still exists, and the newest input frame is fresher than
    // the staleness window.
    // One coherent guarded read: live PID AND <=500 ms input from the
    // currently observed PID/config generation.
    bool TryGetActiveSnapshot( HMVR_InputFrame &out, HMVR_Config &config );

    // Hold this while using Section()/HapticEvent(), protecting mapping
    // lifetime against worker recovery. These pointers must not escape.
    std::unique_lock<std::mutex> LockObjects() { return std::unique_lock<std::mutex>( state_mutex_ ); }

    // Raw mapped section for the haptic-ring producer and status writer;
    // nullptr until the section is open.
    HMVR_Section *Section() { return section_; }

    // Consumer-created haptic event, signaled after each ring publish;
    // nullptr until opened.
    HANDLE HapticEvent() { return haptic_event_; }

private:
    void WorkerProc();
    bool TryOpenObjects();
    void CloseObjects();
    void CloseObjectsLocked();
    void ObserveGenerationLocked();

    HANDLE stop_event_ = nullptr;      // unnamed, private to the driver
    HANDLE input_event_ = nullptr;     // Global\HIDMaestroVR_InputEvent
    HANDLE haptic_event_ = nullptr;    // Global\HIDMaestroVR_HapticEvent
    HANDLE mapping_ = nullptr;
    HMVR_Section *section_ = nullptr;

    std::thread worker_;
    std::atomic<bool> running_{ false };

    // Mutex protects internal POD snapshot and mapping lifetime. A POD
    // seqlock between C++ threads alone would still be a data race.
    std::mutex state_mutex_;
    HMVR_InputFrame snap_{};
    bool have_snapshot_ = false;
    uint64_t generation_pid_ = 0;
    uint64_t generation_seq_ = 0;
    uint64_t generation_start_qpc_ = 0;
    uint64_t snapshot_pid_ = 0;
    uint64_t snapshot_generation_ = 0;
};
