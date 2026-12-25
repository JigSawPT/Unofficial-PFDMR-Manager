package pfdm;

import android.content.ClipData;
import android.graphics.Rect;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.net.Credentials;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Bundle;
import android.os.IBinder;
import android.os.Looper;
import android.os.Process;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.InputEvent;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.Surface;

import java.io.BufferedReader;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Low-latency 2D window H.264 streamer + in-process input injector for Play For Dream MR (Android 14).
 *
 * Uses DisplayControl.createDisplay (bypasses Android 14's SurfaceControl.createDisplay -> DisplayManager shim)
 * + SurfaceControl.Transaction.setDisplayLayerStack(displayId) -> hardware H.264 MediaCodec (0 B-frames, low-latency)
 * + InputManagerGlobal.injectInputEvent with InputEvent.setDisplayId(displayId).
 *
 * Usage:
 *   CLASSPATH=/data/local/tmp/pfdm-winstream.jar app_process / pfdm.WinStream DISPLAY_ID WIDTH HEIGHT PORT [BITRATE] [MAXFPS] [RAW=0|1]
 */
public final class WinStream {
    private static final int FLAG_MARKER = 0x40000000;

    private static Class<?> loadDisplayControl() throws Exception {
        Class<?> factory = Class.forName("com.android.internal.os.ClassLoaderFactory");
        Method create = factory.getDeclaredMethod("createClassLoader",
                String.class, String.class, String.class, ClassLoader.class, int.class, boolean.class, String.class);
        ClassLoader loader = (ClassLoader) create.invoke(null, "/system/framework/services.jar",
                null, null, ClassLoader.getSystemClassLoader(), 0, true, null);
        Class<?> dc = loader.loadClass("com.android.server.display.DisplayControl");
        Method load = Runtime.class.getDeclaredMethod("loadLibrary0", Class.class, String.class);
        load.setAccessible(true);
        load.invoke(Runtime.getRuntime(), dc, "android_servers");
        return dc;
    }

    private static MediaCodec createLowLatencyEncoder(int width, int height, int bitrate, int maxFps) throws IOException {
        MediaFormat fmt = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, width, height);
        fmt.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
        fmt.setInteger(MediaFormat.KEY_BIT_RATE, bitrate);
        fmt.setInteger(MediaFormat.KEY_FRAME_RATE, maxFps);
        fmt.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 2);
        fmt.setLong(MediaFormat.KEY_REPEAT_PREVIOUS_FRAME_AFTER, 100_000);
        fmt.setFloat("max-fps-to-encoder", (float) maxFps);
        fmt.setInteger("max-bframes", 0);
        fmt.setInteger("low-latency", 1);
        fmt.setInteger("priority", 0);

        MediaCodec codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC);
        try {
            codec.configure(fmt, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
            System.out.println("CODEC_CONFIGURED low-latency=1 max-bframes=0");
            return codec;
        } catch (Throwable t) {
            System.out.println("CODEC_LOWLAT_FALLBACK: " + t);
            codec.release();
        }
        MediaFormat fb = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, width, height);
        fb.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
        fb.setInteger(MediaFormat.KEY_BIT_RATE, bitrate);
        fb.setInteger(MediaFormat.KEY_FRAME_RATE, maxFps);
        fb.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 2);
        fb.setLong(MediaFormat.KEY_REPEAT_PREVIOUS_FRAME_AFTER, 100_000);
        fb.setFloat("max-fps-to-encoder", (float) maxFps);
        MediaCodec codec2 = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC);
        codec2.configure(fb, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
        System.out.println("CODEC_CONFIGURED fallback");
        return codec2;
    }

    static final class InputInjector {
        private final int displayId;
        private final Object imGlobal;
        private final Method injectMethod;
        private final Method setDisplayIdMethod;
        private final KeyCharacterMap kcm;
        private long downTime = 0;

        InputInjector(int displayId) throws Exception {
            this.displayId = displayId;
            Class<?> imgClass = Class.forName("android.hardware.input.InputManagerGlobal");
            this.imGlobal = imgClass.getMethod("getInstance").invoke(null);
            this.injectMethod = imgClass.getMethod("injectInputEvent", InputEvent.class, int.class);
            this.setDisplayIdMethod = InputEvent.class.getMethod("setDisplayId", int.class);
            this.kcm = KeyCharacterMap.load(KeyCharacterMap.VIRTUAL_KEYBOARD);
        }

        private boolean inject(InputEvent ev, int mode) {
            try {
                setDisplayIdMethod.invoke(ev, displayId);
                Object res = injectMethod.invoke(imGlobal, ev, mode);
                return Boolean.TRUE.equals(res);
            } catch (Throwable t) {
                System.out.println("INJECT_ERR: " + t);
                return false;
            }
        }

        boolean touch(int action, float x, float y) {
            long now = SystemClock.uptimeMillis();
            if (action == MotionEvent.ACTION_DOWN) {
                downTime = now;
            } else if (downTime == 0) {
                downTime = now;
            }
            MotionEvent.PointerProperties[] props = new MotionEvent.PointerProperties[]{new MotionEvent.PointerProperties()};
            props[0].id = 0;
            props[0].toolType = MotionEvent.TOOL_TYPE_FINGER;
            MotionEvent.PointerCoords[] coords = new MotionEvent.PointerCoords[]{new MotionEvent.PointerCoords()};
            coords[0].x = x;
            coords[0].y = y;
            coords[0].pressure = (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) ? 0.0f : 1.0f;
            coords[0].size = 1.0f;
            MotionEvent ev = MotionEvent.obtain(downTime, now, action, 1, props, coords,
                    0, 0, 1.0f, 1.0f, 0, 0, InputDevice.SOURCE_TOUCHSCREEN, 0);
            try {
                return inject(ev, 0);
            } finally {
                ev.recycle();
                if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                    downTime = 0;
                }
            }
        }

        boolean tap(float x, float y) {
            boolean ok1 = touch(MotionEvent.ACTION_DOWN, x, y);
            try { Thread.sleep(20); } catch (InterruptedException ignored) {}
            boolean ok2 = touch(MotionEvent.ACTION_UP, x, y);
            return ok1 && ok2;
        }

        boolean scroll(float x, float y, float vscroll, float hscroll) {
            long now = SystemClock.uptimeMillis();
            MotionEvent.PointerProperties[] props = new MotionEvent.PointerProperties[]{new MotionEvent.PointerProperties()};
            props[0].id = 0;
            props[0].toolType = MotionEvent.TOOL_TYPE_MOUSE;
            MotionEvent.PointerCoords[] coords = new MotionEvent.PointerCoords[]{new MotionEvent.PointerCoords()};
            coords[0].x = x;
            coords[0].y = y;
            coords[0].setAxisValue(MotionEvent.AXIS_VSCROLL, vscroll);
            coords[0].setAxisValue(MotionEvent.AXIS_HSCROLL, hscroll);
            MotionEvent ev = MotionEvent.obtain(now, now, MotionEvent.ACTION_SCROLL, 1, props, coords,
                    0, 0, 1.0f, 1.0f, 0, 0, InputDevice.SOURCE_MOUSE, 0);
            try {
                return inject(ev, 0);
            } finally {
                ev.recycle();
            }
        }

        // Each modifier also goes as its own key, pressed before and released after, as from a
        // keyboard. Given only in the meta state, Ctrl was dropped on the way to Termux (Ctrl+C arrived as "c").
        private static final int[][] MODIFIERS = {
                {KeyEvent.META_CTRL_ON, KeyEvent.KEYCODE_CTRL_LEFT, KeyEvent.META_CTRL_ON | KeyEvent.META_CTRL_LEFT_ON},
                {KeyEvent.META_ALT_ON, KeyEvent.KEYCODE_ALT_LEFT, KeyEvent.META_ALT_ON | KeyEvent.META_ALT_LEFT_ON},
                {KeyEvent.META_SHIFT_ON, KeyEvent.KEYCODE_SHIFT_LEFT, KeyEvent.META_SHIFT_ON | KeyEvent.META_SHIFT_LEFT_ON}};

        private boolean keyEvent(long down, long time, int action, int keyCode, int metaState) {
            return inject(new KeyEvent(down, time, action, keyCode, 0, metaState,
                    KeyCharacterMap.VIRTUAL_KEYBOARD, 0, 0, InputDevice.SOURCE_KEYBOARD), 0);
        }

        boolean key(int keyCode, int metaState) {
            long now = SystemClock.uptimeMillis();
            boolean ok = true;
            int held = 0;
            for (int[] m : MODIFIERS) {
                if ((metaState & m[0]) != 0) {
                    held |= m[2];
                    ok &= keyEvent(now, now, KeyEvent.ACTION_DOWN, m[1], held);
                }
            }
            ok &= keyEvent(now, now, KeyEvent.ACTION_DOWN, keyCode, metaState);
            ok &= keyEvent(now, now + 10, KeyEvent.ACTION_UP, keyCode, metaState);
            for (int i = MODIFIERS.length - 1; i >= 0; i--) {
                int[] m = MODIFIERS[i];
                if ((metaState & m[0]) != 0) {
                    held &= ~m[2];
                    ok &= keyEvent(now, now + 12, KeyEvent.ACTION_UP, m[1], held);
                }
            }
            return ok;
        }

        // Text the virtual keyboard map cannot type (accents, euro, emoji) goes through the Android
        // clipboard and is pasted into the window, as scrcpy does on Android 14.
        boolean paste(String s) {
            try {
                Class<?> sm = Class.forName("android.os.ServiceManager");
                IBinder binder = (IBinder) sm.getMethod("getService", String.class).invoke(null, "clipboard");
                Object clipboard = Class.forName("android.content.IClipboard$Stub").getMethod("asInterface", IBinder.class).invoke(null, binder);
                ClipData clip = ClipData.newPlainText(null, s);
                for (Method m : clipboard.getClass().getMethods()) {
                    if (!m.getName().equals("setPrimaryClip")) continue;
                    Class<?>[] types = m.getParameterTypes();
                    Object[] values = new Object[types.length];
                    int strings = 0;
                    for (int i = 0; i < types.length; i++) {
                        if (types[i] == ClipData.class) values[i] = clip;
                        else if (types[i] == String.class) values[i] = strings++ == 0 ? "com.android.shell" : null;
                        else if (types[i] == int.class) values[i] = 0;
                    }
                    m.invoke(clipboard, values);
                    // KEYCODE_PASTE, waiting until the app has handled it: the next paste would replace the clipboard
                    // before the app read it (e.g. accented letters arrived as euro signs).
                    long now = SystemClock.uptimeMillis();
                    boolean down = inject(new KeyEvent(now, now, KeyEvent.ACTION_DOWN, 279, 0, 0, KeyCharacterMap.VIRTUAL_KEYBOARD, 0, 0, InputDevice.SOURCE_KEYBOARD), 2);
                    boolean up = inject(new KeyEvent(now, now + 10, KeyEvent.ACTION_UP, 279, 0, 0, KeyCharacterMap.VIRTUAL_KEYBOARD, 0, 0, InputDevice.SOURCE_KEYBOARD), 2);
                    SystemClock.sleep(40);
                    return down && up;
                }
            } catch (Throwable t) {
                System.out.println("WINSTREAM_PASTE_ERR " + t);
            }
            return false;
        }

        boolean text(String s) {
            KeyEvent[] events = kcm.getEvents(s.toCharArray());
            if (events == null || events.length == 0) {
                return false;
            }
            boolean allOk = true;
            for (KeyEvent ev : events) {
                if (!inject(ev, 0)) {
                    allOk = false;
                }
            }
            return allOk;
        }
    }

    // One program per session. "S DISPLAY WIDTH HEIGHT" moves the picture and the input to another app
    // window without starting the program again (about 2 s of the 3.2-3.5 s an app switch took). Everything sent after a
    // FLAG_SWITCH packet (payload: width, height, display, 0 as shorts) belongs to the new window.
    private static final int FLAG_SWITCH = 0x20000000;
    // A FLAG_CLIP packet answers the G command: the headset clipboard as UTF-8 text (may be empty).
    private static final int FLAG_CLIP = 0x10000000;

    // The headset's clipboard as text, or null (Ctrl+C in the live view also copies to this PC).
    static String readClipboard() {
        try {
            Class<?> sm = Class.forName("android.os.ServiceManager");
            IBinder binder = (IBinder) sm.getMethod("getService", String.class).invoke(null, "clipboard");
            Object clipboard = Class.forName("android.content.IClipboard$Stub").getMethod("asInterface", IBinder.class).invoke(null, binder);
            for (Method m : clipboard.getClass().getMethods()) {
                if (!m.getName().equals("getPrimaryClip")) continue;
                Class<?>[] types = m.getParameterTypes();
                Object[] values = new Object[types.length];
                int strings = 0;
                for (int i = 0; i < types.length; i++) {
                    if (types[i] == String.class) values[i] = strings++ == 0 ? "com.android.shell" : null;
                    else if (types[i] == int.class) values[i] = 0;
                }
                ClipData clip = (ClipData) m.invoke(clipboard, values);
                if (clip != null && clip.getItemCount() > 0 && clip.getItemAt(0).getText() != null) return clip.getItemAt(0).getText().toString();
                return null;
            }
        } catch (Throwable t) {
            System.out.println("WINSTREAM_CLIP_ERR " + t);
        }
        return null;
    }

    /** The first client that is the shell user (adb's own connection); any other is closed and the wait goes on. */
    static LocalSocket acceptShellClient(LocalServerSocket server) throws IOException {
        while (true) {
            LocalSocket candidate = server.accept();
            Credentials peer = null;
            try {
                peer = candidate.getPeerCredentials();
            } catch (Throwable ignored) { }
            if (peer != null && peer.getUid() == Process.SHELL_UID) return candidate;
            System.out.println("WINSTREAM_PEER_REJECTED uid=" + (peer == null ? -1 : peer.getUid()));
            System.out.flush();
            try { candidate.close(); } catch (Throwable ignored) { }
        }
    }

    public static void main(String[] args) throws Exception {
        // One paste and exit: the Home cursor keyboard types the euro, accents and emoji in an
        // Android window the same way the live view does. Usage: WinStream paste DISPLAY_ID BASE64_UTF8 [resource=...]
        // The headset's clipboard as text, once: Ctrl+C in the live view also copies to this PC.
        // Usage: WinStream getclip [resource=...]. Prints WINSTREAM_CLIP <base64 UTF-8> or WINSTREAM_CLIP_NONE.
        if (args.length >= 1 && "getclip".equals(args[0])) {
            String text = readClipboard();
            System.out.println(text == null || text.isEmpty() ? "WINSTREAM_CLIP_NONE"
                    : "WINSTREAM_CLIP " + java.util.Base64.getEncoder().encodeToString(text.getBytes(java.nio.charset.StandardCharsets.UTF_8)));
            System.out.flush();
            Runtime.getRuntime().halt(0);
        }
        if (args.length >= 3 && "paste".equals(args[0])) {
            boolean ok = false;
            try {
                String text = new String(java.util.Base64.getDecoder().decode(args[2]), "UTF-8");
                ok = !text.isEmpty() && new InputInjector(Integer.parseInt(args[1])).paste(text);
            } catch (Throwable t) {
                System.out.println("WINSTREAM_PASTE_ERR " + t);
            }
            System.out.println(ok ? "WINSTREAM_PASTE_OK" : "WINSTREAM_PASTE_FAIL");
            System.out.flush();
            Runtime.getRuntime().halt(ok ? 0 : 1);
        }
        if (args.length < 4) {
            System.err.println("Usage: WinStream DISPLAY_ID WIDTH HEIGHT SOCKET [BITRATE] [MAXFPS] [RAW=0|1]");
            Runtime.getRuntime().halt(2);
        }
        int[] target = {Integer.parseInt(args[0]), Integer.parseInt(args[1]), Integer.parseInt(args[2])};
        final String socketName = args[3];
        if (!socketName.matches("pfdm_window_[0-9a-f]{8}")) {
            System.err.println("WINSTREAM_REFUSED socket name");
            Runtime.getRuntime().halt(2);
        }
        final int bitrate = args.length > 4 ? Integer.parseInt(args[4]) : 8_000_000;
        final int maxFps = args.length > 5 ? Integer.parseInt(args[5]) : 60;
        final boolean rawMode = args.length > 6 && "1".equals(args[6]);

        try { Looper.prepareMainLooper(); } catch (Throwable ignored) {}

        Class<?> dc = loadDisplayControl();
        final Method createDisp = dc.getMethod("createDisplay", String.class, boolean.class);
        final Method destroyDisp = dc.getMethod("destroyDisplay", IBinder.class);

        final AtomicBoolean running = new AtomicBoolean(true);
        final AtomicReference<int[]> switchTo = new AtomicReference<>(null);
        final Object switchLock = new Object();
        final AtomicReference<InputInjector> injectorRef = new AtomicReference<>(null);
        final AtomicReference<MediaCodec> codecRef = new AtomicReference<>(null);
        // A named local socket and only the shell user (adb): this program can touch and type in any app and read the clipboard, and a
        // TCP port on 127.0.0.1 answers whichever app on the headset connects first.
        LocalServerSocket server = new LocalServerSocket(socketName);
        final AtomicBoolean connected = new AtomicBoolean(false);
        // LocalServerSocket.accept has no time limit.
        Thread lonely = new Thread(() -> {
            try { Thread.sleep(30_000); } catch (InterruptedException ignored) { return; }
            if (!connected.get()) {
                System.out.println("WINSTREAM_NOBODY_CONNECTED");
                System.out.flush();
                Runtime.getRuntime().halt(3);
            }
        });
        lonely.setDaemon(true);
        lonely.start();
        System.out.println("WINSTREAM_LISTENING socket=" + socketName + " display=" + target[0] + " " + target[1] + "x" + target[2] + " raw=" + rawMode);
        System.out.flush();

        final LocalSocket socket;
        try {
            socket = acceptShellClient(server);
            connected.set(true);
        } finally {
            server.close();
        }
        socket.setSendBufferSize(512 * 1024);
        final DataOutputStream out = new DataOutputStream(socket.getOutputStream());
        final Object outLock = new Object();
        System.out.println("WINSTREAM_CONNECTED");
        System.out.flush();

        if (!rawMode) {
            synchronized (outLock) {
                out.write(new byte[]{'P', 'F', 'D', 'M'});
                out.writeShort(1); // version
                out.writeShort(target[1]);
                out.writeShort(target[2]);
                out.writeShort(target[0]);
                out.writeInt(0);
                out.flush();
            }
        }

        // Input reader thread on the same socket; while a window is being switched there is no injector and input is dropped.
        Thread inThread = new Thread(() -> {
            try (BufferedReader br = new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.UTF_8))) {
                String line;
                while (running.get() && (line = br.readLine()) != null) {
                    line = line.trim();
                    if (line.isEmpty()) continue;
                    if (line.equals("Q")) {
                        running.set(false);
                        synchronized (switchLock) { switchLock.notifyAll(); }
                        break;
                    }
                    if (line.equals("I")) {
                        MediaCodec c = codecRef.get();
                        if (c != null) {
                            Bundle b = new Bundle();
                            b.putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0);
                            try { c.setParameters(b); } catch (Throwable ignored) {}
                        }
                        continue;
                    }
                    String[] p = line.split(" ");
                    String cmd = p[0];
                    if (cmd.equals("S") && p.length >= 4) {
                        switchTo.set(new int[]{Integer.parseInt(p[1]), Integer.parseInt(p[2]), Integer.parseInt(p[3])});
                        synchronized (switchLock) { switchLock.notifyAll(); }
                        continue;
                    }
                    if (cmd.equals("G")) {
                        String clip = readClipboard();
                        byte[] bytes = clip == null ? new byte[0] : clip.getBytes(StandardCharsets.UTF_8);
                        synchronized (outLock) {
                            out.writeLong(0);
                            out.writeInt(FLAG_CLIP);
                            out.writeInt(bytes.length);
                            out.write(bytes);
                            out.flush();
                        }
                        continue;
                    }
                    InputInjector injector = injectorRef.get();
                    if (injector == null) continue;
                    long ackSeq = -1;
                    if (cmd.equals("T") && p.length >= 3) {
                        injector.tap(Float.parseFloat(p[1]), Float.parseFloat(p[2]));
                        if (p.length >= 4) ackSeq = Long.parseLong(p[3]);
                    } else if (cmd.equals("D") && p.length >= 3) {
                        injector.touch(MotionEvent.ACTION_DOWN, Float.parseFloat(p[1]), Float.parseFloat(p[2]));
                        if (p.length >= 4) ackSeq = Long.parseLong(p[3]);
                    } else if (cmd.equals("M") && p.length >= 3) {
                        injector.touch(MotionEvent.ACTION_MOVE, Float.parseFloat(p[1]), Float.parseFloat(p[2]));
                    } else if (cmd.equals("U") && p.length >= 3) {
                        injector.touch(MotionEvent.ACTION_UP, Float.parseFloat(p[1]), Float.parseFloat(p[2]));
                        if (p.length >= 4) ackSeq = Long.parseLong(p[3]);
                    } else if (cmd.equals("X") && p.length >= 3) {
                        // The end of a drag that must never count as a tap (the wheel in an app without a wheel).
                        injector.touch(MotionEvent.ACTION_CANCEL, Float.parseFloat(p[1]), Float.parseFloat(p[2]));
                    } else if (cmd.equals("W") && p.length >= 4) {
                        float h = p.length >= 5 ? Float.parseFloat(p[4]) : 0.0f;
                        injector.scroll(Float.parseFloat(p[1]), Float.parseFloat(p[2]), Float.parseFloat(p[3]), h);
                        if (p.length >= 6) ackSeq = Long.parseLong(p[5]);
                    } else if (cmd.equals("K") && p.length >= 2) {
                        int meta = p.length >= 3 ? Integer.parseInt(p[2]) : 0;
                        injector.key(Integer.parseInt(p[1]), meta);
                        if (p.length >= 4) ackSeq = Long.parseLong(p[3]);
                    } else if (line.startsWith("P ") && line.length() > 2) {
                        injector.paste(new String(java.util.Base64.getDecoder().decode(line.substring(2)), StandardCharsets.UTF_8));
                    } else if (line.startsWith("C ") && line.length() > 2) {
                        injector.text(line.substring(2));
                    }
                    if (!rawMode && ackSeq >= 0) {
                        synchronized (outLock) {
                            out.writeLong(ackSeq);
                            out.writeInt(FLAG_MARKER);
                            out.writeInt(0);
                            out.flush();
                        }
                    }
                }
            } catch (Throwable ignored) {
            } finally {
                running.set(false);
                synchronized (switchLock) { switchLock.notifyAll(); }
            }
        }, "pfdm-input");
        inThread.setDaemon(true);
        inThread.start();

        long frames = 0;
        long bytesTotal = 0;
        try {
            while (running.get()) {
                final int displayId = target[0], width = target[1], height = target[2];
                if (displayId <= 0 || width <= 0 || height <= 0) {
                    // Standby mode: VM + DisplayControl + socket are warm, with zero codec/display overhead.
                    System.out.println("WINSTREAM_STANDBY");
                    System.out.flush();
                    synchronized (switchLock) {
                        while (running.get() && switchTo.get() == null) {
                            try { switchLock.wait(1000); } catch (InterruptedException ignored) {}
                        }
                    }
                } else {
                    // The hardware encoder does not take very large windows (Discord opened at 4320 x 2880);
                    // the picture is scaled to at most 1920 on its longer side, input stays in the window's own pixels.
                    final float scale = Math.min(1f, 1920f / Math.max(width, height));
                    final int encWidth = Math.max(16, ((int) (width * scale)) & ~7);
                    final int encHeight = Math.max(16, ((int) (height * scale)) & ~7);
                    final MediaCodec codec = createLowLatencyEncoder(encWidth, encHeight, bitrate, maxFps);
                    final Surface surface = codec.createInputSurface();
                    codec.start();
                    final IBinder display = (IBinder) createDisp.invoke(null, "pfdm-winstream", false);
                    System.out.println("WINSTREAM_DISPLAY_CREATED token=" + display);
                    System.out.flush();
                    try {
                        Class<?> tc = Class.forName("android.view.SurfaceControl$Transaction");
                        Object tx = tc.getConstructor().newInstance();
                        Rect rect = new Rect(0, 0, width, height);
                        Rect encoded = new Rect(0, 0, encWidth, encHeight);
                        tc.getMethod("setDisplaySurface", IBinder.class, Surface.class).invoke(tx, display, surface);
                        tc.getMethod("setDisplayProjection", IBinder.class, int.class, Rect.class, Rect.class).invoke(tx, display, 0, rect, encoded);
                        tc.getMethod("setDisplayLayerStack", IBinder.class, int.class).invoke(tx, display, displayId);
                        tc.getMethod("apply").invoke(tx);
                        System.out.println("WINSTREAM_READY layerStack=" + displayId + " " + width + "x" + height);
                        System.out.flush();
                        codecRef.set(codec);
                        injectorRef.set(new InputInjector(displayId));
                        // A still window (the App Store) reached the PC about 0.25 s after READY,
                        // a moving one (VLC) at once. Nudge the projection by one pixel and back so the compositor draws this
                        // display now, then ask the encoder for a key frame.
                        final Object nudgeTx = tx;
                        final Class<?> nudgeClass = tc;
                        Thread nudge = new Thread(() -> {
                            try {
                                Thread.sleep(15);
                                Rect smaller = new Rect(0, 0, Math.max(1, width - 1), height);
                                nudgeClass.getMethod("setDisplayProjection", IBinder.class, int.class, Rect.class, Rect.class).invoke(nudgeTx, display, 0, smaller, encoded);
                                nudgeClass.getMethod("apply").invoke(nudgeTx);
                                Thread.sleep(15);
                                nudgeClass.getMethod("setDisplayProjection", IBinder.class, int.class, Rect.class, Rect.class).invoke(nudgeTx, display, 0, rect, encoded);
                                nudgeClass.getMethod("apply").invoke(nudgeTx);
                                Bundle sync = new Bundle();
                                sync.putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0);
                                codec.setParameters(sync);
                                System.out.println("WINSTREAM_NUDGED");
                                System.out.flush();
                            } catch (Throwable t) { System.out.println("WINSTREAM_NUDGE_ERR: " + t); System.out.flush(); }
                        }, "pfdm-nudge");
                        nudge.setDaemon(true);
                        nudge.start();
                        boolean firstOut = true;

                        // Encoder drain loop, until the session ends or another window is asked for
                        MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
                        byte[] buf = new byte[1 << 20];
                        while (running.get() && switchTo.get() == null) {
                            int idx = codec.dequeueOutputBuffer(info, 50_000);
                            if (idx < 0) continue;
                            ByteBuffer bb = codec.getOutputBuffer(idx);
                            if (bb != null && info.size > 0) {
                                if (buf.length < info.size) buf = new byte[info.size];
                                bb.position(info.offset);
                                bb.get(buf, 0, info.size);
                                synchronized (outLock) {
                                    if (!rawMode) {
                                        out.writeLong(info.presentationTimeUs);
                                        out.writeInt(info.flags);
                                        out.writeInt(info.size);
                                    }
                                    out.write(buf, 0, info.size);
                                    out.flush();
                                }
                                bytesTotal += info.size;
                                if ((info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) == 0) {
                                    frames++;
                                    if (firstOut) { firstOut = false; System.out.println("WINSTREAM_FIRST_FRAME bytes=" + info.size); System.out.flush(); }
                                }
                            }
                            codec.releaseOutputBuffer(idx, false);
                        }
                    } finally {
                        injectorRef.set(null);
                        codecRef.set(null);
                        try { destroyDisp.invoke(null, display); System.out.println("WINSTREAM_DISPLAY_DESTROYED"); } catch (Throwable t) { System.out.println("WINSTREAM_DESTROY_ERR: " + t); }
                        try { codec.stop(); } catch (Throwable ignored) {}
                        try { codec.release(); } catch (Throwable ignored) {}
                        try { surface.release(); } catch (Throwable ignored) {}
                    }
                }
                int[] next = switchTo.getAndSet(null);
                if (next == null || !running.get()) break;
                target = next;
                if (!rawMode) {
                    synchronized (outLock) {
                        out.writeLong(0);
                        out.writeInt(FLAG_SWITCH);
                        out.writeInt(8);
                        out.writeShort(target[1]);
                        out.writeShort(target[2]);
                        out.writeShort(target[0]);
                        out.writeShort(0);
                        out.flush();
                    }
                }
                System.out.println("WINSTREAM_SWITCHED display=" + target[0] + " " + target[1] + "x" + target[2]);
                System.out.flush();
            }
            System.out.println("WINSTREAM_DONE frames=" + frames + " bytes=" + bytesTotal);
        } catch (IOException closed) {
            System.out.println("WINSTREAM_CLOSED: " + closed.getMessage());
        } finally {
            running.set(false);
            try { socket.close(); } catch (Throwable ignored) {}
            System.out.println("WINSTREAM_STOPPED");
            System.out.flush();
            System.err.flush();
            // Avoid bionic FORTIFY crash in libandroid_servers.so static destructors on exit
            Runtime.getRuntime().halt(0);
        }
    }
}
