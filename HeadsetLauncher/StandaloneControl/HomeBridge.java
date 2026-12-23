package pt.pfdm.standaloneinput;

/** Explicit, process-local activation of our already owned native worker.
 * Installing the host or constructing this object starts nothing. The caller
 * retains this instance and its DexClassLoader across Home mode sessions.
 */
public final class HomeBridge {
    interface NativeApi {
        void load(String library);
        int enable(int value);
    }

    private static final NativeApi SYSTEM = new NativeApi() {
        public void load(String library) { System.load(library); }
        public int enable(int value) { return nativeEnable(value); }
    };

    private final NativeApi api;
    private String loadedLibrary;

    public HomeBridge() { this(SYSTEM); }
    HomeBridge(NativeApi api) { this.api = api; }

    public synchronized int enable(String library, int value) {
        if (value != 0 && value != 1)
            throw new IllegalArgumentException("Home input mode must be zero or one");
        if (library == null || library.length() == 0)
            throw new IllegalArgumentException("Own native library path is required");
        if (loadedLibrary == null) {
            api.load(library);
            loadedLibrary = library;
        } else if (!loadedLibrary.equals(library)) {
            throw new IllegalStateException("A Home bridge instance belongs to one native library");
        }
        // This call, not System.load or a mode ACK, proves the activation API ran.
        return api.enable(value);
    }

    private static native int nativeEnable(int value);
}
