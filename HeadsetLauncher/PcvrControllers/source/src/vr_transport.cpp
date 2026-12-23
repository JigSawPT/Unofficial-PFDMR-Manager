// Driver-side IPC consumer for the HIDMaestroVR section (issue #32).
//
// Grounding:
//   * Two-phase worker (bootstrap poll gated by a 200 ms stop-event wait,
//     then a 500 ms WaitForMultipleObjects steady state that recycles on
//     any non-signal result): driver.c SharedInputWorkerProc. One
//     deliberate simplification vs driver.c: the stop event here is a
//     PRIVATE unnamed auto-reset event that only this driver's Cleanup
//     ever sets, so the shared-named-event pathologies driver.c defends
//     against (foreign sweeps signaling it, a sibling's ResetEvent
//     eating the teardown signal, issue #38) cannot occur, and the
//     signal alone is a trustworthy exit condition.
//   * 4-retry seqlock read with the odd/torn frame skipped: driver.c
//     ReadSharedInput.
//   * The 500 ms recycle timeout is kept from driver.c; the stale-seqno
//     recycle counter is dropped because this section has exactly one
//     consumer generation per handshake (consumerPid CAS) rather than
//     driver.c's shared-by-name events that can outlive their writer.

#include "vr_transport.h"

#include "driver_log.h"

HmVrTransport::~HmVrTransport()
{
    Stop();
}

void HmVrTransport::Start()
{
    if ( running_.exchange( true ) )
        return;
    stop_event_ = CreateEventW( nullptr, FALSE, FALSE, nullptr );
    if ( !stop_event_ )
    {
        running_ = false;
        return;
    }
    worker_ = std::thread( &HmVrTransport::WorkerProc, this );
}

void HmVrTransport::Stop()
{
    if ( !running_.exchange( false ) )
        return;
    if ( stop_event_ )
        SetEvent( stop_event_ );
    if ( worker_.joinable() )
        worker_.join();
    CloseObjects();
    if ( stop_event_ )
    {
        CloseHandle( stop_event_ );
        stop_event_ = nullptr;
    }
}

bool HmVrTransport::TryOpenObjects()
{
    std::lock_guard<std::mutex> lock( state_mutex_ );
    if ( section_ != nullptr && input_event_ != nullptr )
        return true;

    if ( input_event_ == nullptr )
    {
        input_event_ = OpenEventW( SYNCHRONIZE, FALSE, HMVR_INPUT_EVENT_NAME );
        if ( input_event_ == nullptr )
            return false;
    }

    if ( haptic_event_ == nullptr )
    {
        haptic_event_ = OpenEventW( EVENT_MODIFY_STATE, FALSE, HMVR_HAPTIC_EVENT_NAME );
        if ( haptic_event_ == nullptr )
            return false;
    }

    if ( mapping_ == nullptr )
    {
        // Write access is required: the driver produces the haptic ring
        // and the status block inside the same section.
        mapping_ = OpenFileMappingW( FILE_MAP_READ | FILE_MAP_WRITE, FALSE, HMVR_SECTION_NAME );
        if ( mapping_ == nullptr )
            return false;
    }

    if ( section_ == nullptr )
    {
        section_ = (HMVR_Section *)MapViewOfFile( mapping_, FILE_MAP_READ | FILE_MAP_WRITE, 0, 0, HMVR_SECTION_SIZE );
        if ( section_ == nullptr )
            return false;
        if ( section_->magic != HMVR_MAGIC || section_->abiVersion != HMVR_ABI_VERSION )
        {
            DriverLog( "hidmaestro: section magic/abi mismatch (%08x/%u), ignoring",
                section_->magic, section_->abiVersion );
            CloseObjectsLocked();
            return false;
        }
        DriverLog( "hidmaestro: IPC section attached" );
    }
    return true;
}

void HmVrTransport::CloseObjects()
{
    std::lock_guard<std::mutex> lock( state_mutex_ );
    CloseObjectsLocked();
}

void HmVrTransport::CloseObjectsLocked()
{
    have_snapshot_ = false;
    generation_pid_ = generation_seq_ = generation_start_qpc_ = 0;
    snapshot_pid_ = snapshot_generation_ = 0;
    if ( section_ )
    {
        UnmapViewOfFile( section_ );
        section_ = nullptr;
    }
    if ( mapping_ )
    {
        CloseHandle( mapping_ );
        mapping_ = nullptr;
    }
    if ( input_event_ )
    {
        CloseHandle( input_event_ );
        input_event_ = nullptr;
    }
    if ( haptic_event_ )
    {
        CloseHandle( haptic_event_ );
        haptic_event_ = nullptr;
    }
}

void HmVrTransport::WorkerProc()
{
    for ( ;; )
    {
        // Phase 1: bootstrap. Poll for the consumer-created objects,
        // staying responsive to Stop on every 200 ms tick.
        while ( running_ && !TryOpenObjects() )
        {
            if ( WaitForSingleObject( stop_event_, 200 ) == WAIT_OBJECT_0 )
                return;
            if ( !running_ )
                return;
        }
        if ( !running_ )
            return;

        // Phase 2: steady state.
        HANDLE waits[ 2 ] = { stop_event_, input_event_ };
        for ( ;; )
        {
            DWORD rc = WaitForMultipleObjects( 2, waits, FALSE, 500 );
            if ( !running_ || rc == WAIT_OBJECT_0 )
                return;

            if ( rc == WAIT_OBJECT_0 + 1 )
            {
                std::lock_guard<std::mutex> lock( state_mutex_ );
                ObserveGenerationLocked();
                // Seqlock read, driver.c ReadSharedInput shape. A torn or
                // in-progress frame is skipped; the consumer's per-frame
                // SetEvent redelivers within a frame interval.
                volatile HMVR_Section *src = section_;
                HMVR_InputFrame frame;
                uint32_t seq1, seq2;
                int retries = 4;
                do
                {
                    seq1 = src->inputSeqNo;
                    MemoryBarrier();
                    memcpy( &frame, (const void *)&src->input, sizeof( frame ) );
                    MemoryBarrier();
                    seq2 = src->inputSeqNo;
                } while ( ( seq1 != seq2 || ( seq1 & 1 ) ) && --retries > 0 );

                const uint64_t pidAfter = (uint64_t)InterlockedCompareExchange64(
                    (volatile LONG64 *)&section_->consumerPid, 0, 0 );
                const uint64_t generationAfter = (uint64_t)InterlockedCompareExchange64(
                    (volatile LONG64 *)&section_->configSeqNo, 0, 0 );
                if ( seq1 == seq2 && !( seq1 & 1 ) && generation_pid_ != 0 &&
                     pidAfter == generation_pid_ && generationAfter == generation_seq_ &&
                     frame.timestampQpc > generation_start_qpc_ )
                {
                    snap_ = frame;
                    snapshot_pid_ = pidAfter;
                    snapshot_generation_ = generationAfter;
                    have_snapshot_ = true;
                }
                continue;
            }

            // Timeout or failure: recycle handles through phase 1, the
            // driver.c recovery posture for every non-signal wake.
            CloseObjects();
            break;
        }
    }
}

// Caller holds state_mutex_. Each PID/config generation needs a frame
// produced AFTER the driver first observed it; a previous consumer's
// cached input cannot reactivate the controllers.
void HmVrTransport::ObserveGenerationLocked()
{
    if ( section_ == nullptr ) return;
    const uint64_t pid = (uint64_t)InterlockedCompareExchange64(
        (volatile LONG64 *)&section_->consumerPid, 0, 0 );
    const uint64_t generation = (uint64_t)InterlockedCompareExchange64(
        (volatile LONG64 *)&section_->configSeqNo, 0, 0 );
    if ( pid != generation_pid_ || generation != generation_seq_ )
    {
        generation_pid_ = pid;
        generation_seq_ = generation;
        LARGE_INTEGER now{};
        QueryPerformanceCounter( &now );
        generation_start_qpc_ = (uint64_t)now.QuadPart;
        have_snapshot_ = false;
        snapshot_pid_ = snapshot_generation_ = 0;
    }
}

bool HmVrTransport::TryGetActiveSnapshot( HMVR_InputFrame &out, HMVR_Config &config )
{
    std::lock_guard<std::mutex> lock( state_mutex_ );
    if ( section_ == nullptr ) return false;
    ObserveGenerationLocked();
    const uint64_t pid = generation_pid_;
    if ( pid == 0 || pid > MAXDWORD || !have_snapshot_ ||
         snapshot_pid_ != pid || snapshot_generation_ != generation_seq_ )
        return false;

    // 500 ms = 30 expected producer frames at 60 Hz: tolerate scheduling
    // jitter but bound held input from a suspended producer. The same
    // machine's QPC ticks must be nonzero, nonfuture and <=freq/2 old.
    LARGE_INTEGER now, freq;
    if ( !QueryPerformanceCounter( &now ) || !QueryPerformanceFrequency( &freq ) || freq.QuadPart <= 0 )
        return false;
    const uint64_t last = snap_.timestampQpc;
    if ( last == 0 || last <= generation_start_qpc_ || last > (uint64_t)now.QuadPart ||
         (uint64_t)now.QuadPart - last > (uint64_t)freq.QuadPart / 2 )
        return false;

    HANDLE h = OpenProcess( PROCESS_QUERY_LIMITED_INFORMATION, FALSE, (DWORD)pid );
    if ( h == nullptr ) return false;
    DWORD code = 0;
    const bool alive = GetExitCodeProcess( h, &code ) && code == STILL_ACTIVE;
    CloseHandle( h );
    if ( !alive ) return false;
    out = snap_;
    config = section_->config;
    return true;
}
