package pfdm;

import android.content.Intent;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaFormat;
import android.net.Credentials;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Looper;
import android.os.Process;
import android.view.Surface;

import java.io.BufferedOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Method;
import java.net.SocketTimeoutException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * The headset's own clean picture (the Clean mirror).
 *
 * The headset's VR runtime draws one eye, without the lens, straight into a surface it is given with the broadcast
 * com.yvr.action.SCREEN_REC_STATUS_CHANGED (displayId, target_surface, eye 0/1/2, fps divider); displayId -1 stops it.
 * While it draws, persist.sys.single_eye_display holds the displayId; -1 is the idle value. This helper gives it the
 * input surface of a hardware H.264 encoder and sends the packets to this PC in scrcpy 5.0.1's framed format.
 *
 * It stops the picture on every way out: the end of the PC socket, no heartbeat byte from this PC for six seconds
 * (a PC that vanished, or a Wi-Fi drop that left the connection half open), a shutdown hook, and a finally block.
 * A PC that never connects ends it after fifteen seconds. Each picture has its own display number, and a stop is sent
 * only while the property still holds that number: a late stop never ends a newer picture of the Manager's.
 * The shell that starts it (clean_video.py) also sends the stop until the property reads -1 again, after a crash too.
 * The behaviour above was checked on the headset with the probe this file grew from.
 *
 * Usage (every argument as name=value):
 *   CLASSPATH=... app_process / pfdm.SingleEye resource=TOKEN socket=NAME width=W height=H bitrate=B eye=0|1|2
 *       divider=1..4 cap=0|fps display=N
 */
public final class SingleEye {
    private static final String ACTION = "com.yvr.action.SCREEN_REC_STATUS_CHANGED";
    private static final int HEARTBEAT_TIMEOUT_MS = 6000;
    private static final int ACCEPT_TIMEOUT_MS = 15000;
    private static final String PROPERTY = "persist.sys.single_eye_display";
    private static final AtomicBoolean ASKED = new AtomicBoolean(false);
    private static final AtomicBoolean CONNECTED = new AtomicBoolean(false);
    private static volatile int display = -1;
    private static final AtomicBoolean STOP_SENT = new AtomicBoolean(false);
    private static final AtomicBoolean STOP = new AtomicBoolean(false);

    private static void broadcast(Intent intent) throws Exception {
        Object am = Class.forName("android.app.ActivityManager").getMethod("getService").invoke(null);
        for (Method m : am.getClass().getMethods()) {
            if (!m.getName().equals("broadcastIntentWithFeature")) continue;
            Class<?>[] types = m.getParameterTypes();
            Object[] args = new Object[types.length];
            for (int i = 0; i < types.length; i++) {
                if (types[i] == Intent.class) args[i] = intent;
                else if (types[i] == boolean.class) args[i] = Boolean.FALSE;
                else if (types[i] == int.class) args[i] = Integer.valueOf(0);
            }
            // Android 14 has two shapes of this call; the user id is -1 (all users) in both.
            if (types.length == 16) { args[11] = -1; }
            else if (types.length == 15) { args[10] = -1; }
            else throw new IllegalStateException("broadcastIntentWithFeature has " + types.length + " parameters");
            m.invoke(am, args);
            return;
        }
        throw new IllegalStateException("broadcastIntentWithFeature not found");
    }

    private static String property() {
        try {
            return (String) Class.forName("android.os.SystemProperties").getMethod("get", String.class).invoke(null, PROPERTY);
        } catch (Throwable t) {
            return null;
        }
    }

    private static void stopPicture(String why) {
        if (!ASKED.get() || !STOP_SENT.compareAndSet(false, true)) return;
        // Another picture's number: leave it. -1 may only mean the runtime has not written ours yet (it writes after
        // the start), so the stop goes out then too; with nothing running it changes nothing.
        String now = property();
        if (now != null && !now.equals(String.valueOf(display)) && !now.equals("-1")) {
            say("PICTURE_NOT_OURS " + now + " " + why);
            return;
        }
        try {
            Intent stop = new Intent(ACTION);
            stop.putExtra("displayId", -1);
            stop.addFlags(Intent.FLAG_RECEIVER_FOREGROUND);
            broadcast(stop);
            say("PICTURE_STOPPED " + why);
        } catch (Throwable t) {
            say("PICTURE_STOP_ERROR " + t);
        }
    }

    private static void say(String line) {
        System.out.println(line);
        System.out.flush();
    }

    private static MediaCodec encoder(int width, int height, int bitrate, int frameRate, int cap) throws IOException {
        MediaFormat format = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, width, height);
        format.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
        format.setInteger(MediaFormat.KEY_BIT_RATE, bitrate);
        format.setInteger(MediaFormat.KEY_FRAME_RATE, frameRate);
        // One keyframe a second: a recording starts within a second, and a lost picture heals as fast.
        format.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1);
        format.setInteger("max-bframes", 0);
        format.setInteger("low-latency", 1);
        format.setInteger("priority", 0);
        if (cap > 0) format.setFloat("max-fps-to-encoder", (float) cap);
        MediaCodec codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC);
        try {
            codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
            return codec;
        } catch (Throwable first) {
            say("ENCODER_PLAIN " + first);
            codec.release();
        }
        MediaFormat plain = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, width, height);
        plain.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
        plain.setInteger(MediaFormat.KEY_BIT_RATE, bitrate);
        plain.setInteger(MediaFormat.KEY_FRAME_RATE, frameRate);
        plain.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1);
        MediaCodec second = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC);
        try {
            second.configure(plain, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
            return second;
        } catch (Throwable fallbackError) {
            second.release();
            throw fallbackError;
        }
    }

    private static int number(Map<String, String> args, String name, int low, int high) {
        String text = args.get(name);
        if (text == null) throw new IllegalArgumentException("missing " + name);
        int value = Integer.parseInt(text);
        if (value < low || value > high) throw new IllegalArgumentException(name + " out of range");
        return value;
    }

    static LocalSocket acceptShellClient(LocalServerSocket server) throws IOException {
        while (true) {
            LocalSocket candidate = server.accept();
            Credentials peer = null;
            try {
                peer = candidate.getPeerCredentials();
            } catch (Throwable ignored) { }
            if (peer == null || peer.getUid() != Process.SHELL_UID) {
                say("PEER_REJECTED uid=" + (peer == null ? -1 : peer.getUid()));
                try { candidate.close(); } catch (Throwable ignored) { }
                continue;
            }
            return candidate;
        }
    }

    public static void main(String[] argv) {
        int status = 0;
        MediaCodec codec = null;
        Surface surface = null;
        LocalServerSocket server = null;
        LocalSocket client = null;
        try {
            Map<String, String> args = new HashMap<>();
            for (String a : argv) {
                int eq = a.indexOf('=');
                if (eq <= 0) throw new IllegalArgumentException("arguments are name=value");
                args.put(a.substring(0, eq), a.substring(eq + 1));
            }
            String socketName = args.get("socket");
            if (socketName == null || !socketName.matches("pfdm_clean_[0-9a-f]{8}")) throw new IllegalArgumentException("socket");
            int width = number(args, "width", 64, 4096), height = number(args, "height", 64, 4096);
            int bitrate = number(args, "bitrate", 500000, 60000000);
            int eye = number(args, "eye", 0, 2), divider = number(args, "divider", 1, 4);
            int cap = number(args, "cap", 0, 120);
            display = number(args, "display", 1, 9999);
            try { Looper.prepareMainLooper(); } catch (Throwable ignored) { }
            Runtime.getRuntime().addShutdownHook(new Thread(() -> stopPicture("shutdown")));

            server = new LocalServerSocket(socketName);
            say("LISTENING pid=" + Process.myPid());
            // LocalServerSocket.accept has no time limit, and closing the socket does not wake it on every Android.
            Thread lonely = new Thread(() -> {
                try { Thread.sleep(ACCEPT_TIMEOUT_MS); } catch (InterruptedException ignored) { return; }
                if (!CONNECTED.get()) { say("PC_NEVER_CONNECTED"); Runtime.getRuntime().halt(3); }
            });
            lonely.setDaemon(true);
            lonely.start();
            client = acceptShellClient(server);
            CONNECTED.set(true);
            client.setSendBufferSize(512 * 1024);
            client.setSoTimeout(HEARTBEAT_TIMEOUT_MS);
            final InputStream heartbeat = client.getInputStream();
            Thread watcher = new Thread(() -> {
                byte[] b = new byte[64];
                try {
                    while (!STOP.get()) {
                        if (heartbeat.read(b) < 0) { say("PC_CLOSED"); break; }
                    }
                } catch (SocketTimeoutException timeout) {
                    say("PC_SILENT");
                } catch (Throwable t) {
                    say("PC_GONE " + t);
                }
                STOP.set(true);
                stopPicture("pc");
            });
            watcher.setDaemon(true);
            watcher.start();

            OutputStream out = new BufferedOutputStream(client.getOutputStream(), 65536);
            ByteBuffer head = ByteBuffer.allocate(16).order(ByteOrder.BIG_ENDIAN);
            out.write(0);                          // scrcpy's dummy byte
            head.putInt(0x68323634);               // 'h264'
            head.putInt(0x80000000).putInt(width).putInt(height);   // the picture size, as a session header
            out.write(head.array());
            out.flush();

            int frameRate = cap > 0 ? cap : Math.max(1, 80 / divider);   // the Home runs at 80 Hz on the tested headset
            codec = encoder(width, height, bitrate, frameRate, cap);
            surface = codec.createInputSurface();
            codec.start();

            Intent start = new Intent(ACTION);
            start.putExtra("displayId", display);
            start.putExtra("target_surface", surface);
            start.putExtra("eye", eye);
            start.putExtra("fps", divider);
            start.addFlags(Intent.FLAG_RECEIVER_FOREGROUND);
            long asked = System.nanoTime();
            ASKED.set(true);
            broadcast(start);
            say("PICTURE_ASKED");

            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            byte[] buffer = new byte[1 << 20];
            ByteBuffer frame = ByteBuffer.allocate(12).order(ByteOrder.BIG_ENDIAN);
            boolean first = true;
            while (!STOP.get()) {
                int index = codec.dequeueOutputBuffer(info, 25000);
                if (index < 0) continue;
                ByteBuffer data = codec.getOutputBuffer(index);
                if (data != null && info.size > 0) {
                    if (buffer.length < info.size) buffer = new byte[info.size];
                    data.position(info.offset);
                    data.get(buffer, 0, info.size);
                    boolean config = (info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) != 0;
                    boolean key = (info.flags & MediaCodec.BUFFER_FLAG_KEY_FRAME) != 0;
                    if (first && !config) {
                        first = false;
                        say("FIRST_PICTURE ms=" + (System.nanoTime() - asked) / 1000000);
                    }
                    long flags = info.presentationTimeUs & ((1L << 61) - 1L);
                    if (config) flags |= 1L << 62;
                    if (key) flags |= 1L << 61;
                    frame.clear();
                    frame.putLong(flags).putInt(info.size);
                    try {
                        out.write(frame.array(), 0, 12);
                        out.write(buffer, 0, info.size);
                        out.flush();
                    } catch (IOException closed) {
                        say("PC_WRITE_CLOSED");
                        STOP.set(true);
                    }
                }
                codec.releaseOutputBuffer(index, false);
            }
        } catch (Throwable t) {
            say("ERROR " + t);
            status = 1;
        } finally {
            STOP.set(true);
            stopPicture("end");
            try { Thread.sleep(200); } catch (Throwable ignored) { }
            try { if (client != null) client.close(); } catch (Throwable ignored) { }
            try { if (server != null) server.close(); } catch (Throwable ignored) { }
            try { if (codec != null) codec.stop(); } catch (Throwable ignored) { }
            try { if (codec != null) codec.release(); } catch (Throwable ignored) { }
            try { if (surface != null) surface.release(); } catch (Throwable ignored) { }
            say("ENDED");
            Runtime.getRuntime().halt(status);
        }
    }
}
