package gay.nihil.lena.midikeypad;

import android.annotation.SuppressLint;

import androidx.appcompat.app.ActionBar;
import androidx.appcompat.app.AppCompatActivity;
import androidx.appcompat.content.res.AppCompatResources;

import android.content.Context;
import android.content.pm.ActivityInfo;
import android.graphics.drawable.Drawable;
import android.media.midi.MidiDevice;
import android.media.midi.MidiDeviceInfo;
import android.media.midi.MidiInputPort;
import android.media.midi.MidiManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.widget.Toast;

import java.io.IOException;
import java.util.HashMap;
import java.util.Map;
import java.util.Objects;

import gay.nihil.lena.midikeypad.databinding.ActivityKeypadBinding;

public class KeypadActivity extends AppCompatActivity {

    MidiInputPort port;

    MidiDevice device;

    KeypadHandler handler;

    private final MidiNoteTracker noteTracker = new MidiNoteTracker();
    private final Map<Integer, Integer> activePointerNotes = new HashMap<>();

    int midiChannel = 3;

    int mode = 0;

    /** Null unless the Diagnostics option is on. */
    TapDiagnostics diagnostics;

    // Timestamps of the current event's haptic and MIDI work, for diagnostics.
    private long hapticStartNs;
    private long hapticEndNs;
    private long sendStartNs;
    private long sendEndNs;
    private boolean noteOnSentThisEvent;
    private long lastHandledNs;
    private KeypadData lastDecision;

    /** Null unless the experimental performance-hint option is on and supported. */
    private TouchPerformanceHint performanceHint;

    @SuppressLint("ClickableViewAccessibility")
    View.OnTouchListener touchListener = (v, event) -> {
        TouchPerformanceHint hint = performanceHint;
        if (hint == null) {
            return dispatchTouch(v, event);
        }
        long start = System.nanoTime();
        boolean result = dispatchTouch(v, event);
        hint.reportWork(System.nanoTime() - start);
        return result;
    };

    private boolean dispatchTouch(View v, MotionEvent event) {
        TapDiagnostics diag = diagnostics;
        if (diag == null) {
            return handleTouch(v, event);
        }

        long entryNs = System.nanoTime();
        hapticStartNs = hapticEndNs = sendStartNs = sendEndNs = 0;
        noteOnSentThisEvent = false;
        diag.onAnyEvent(event);
        lastHandledNs = 0;
        lastDecision = null;
        boolean result = handleTouch(v, event);

        int action = event.getActionMasked();
        if (action == MotionEvent.ACTION_MOVE) {
            return result;
        }
        boolean press = action == MotionEvent.ACTION_DOWN
                || action == MotionEvent.ACTION_POINTER_DOWN;
        int note = -1;
        String reason = null;
        if (press) {
            if (port == null) {
                reason = "no_midi_port";
            } else if (lastDecision != null && lastDecision.sendMidi) {
                note = lastDecision.code;
                // Null for ordinary taps; "rescued" when the touch-shape filter sent it.
                reason = handler.lastRejectReason();
            } else {
                reason = handler == null ? "no_handler" : handler.lastRejectReason();
                if (reason == null) {
                    reason = "rejected";
                }
            }
            if (note < 0) {
                diag.scheduleMarkerFade(v);
            }
        }
        diag.setViewSize(v.getWidth(), v.getHeight());
        diag.record(event, entryNs, lastHandledNs == 0 ? entryNs : lastHandledNs,
                hapticStartNs, hapticEndNs, sendStartNs, sendEndNs,
                note, reason, press ? noteOnSentThisEvent : sendEndNs > 0,
                handler == null ? "" : handler.describeState());
        diag.requestReadoutRefresh(v);
        return result;
    }

    private boolean handleTouch(View v, MotionEvent event) {
        if (port == null) {
            return false;
        }

        if (handler == null) {
            return false;
        }

        int action = event.getActionMasked();
        if (action == MotionEvent.ACTION_CANCEL) {
            releaseActivePointerNotes();
            handler.cancelTouches();
            return true;
        }

        KeypadData data = handler.HandleMotionEvent(event);
        if (diagnostics != null) {
            lastHandledNs = System.nanoTime();
            lastDecision = data;
        }
        if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_POINTER_UP) {
            int pointerId = event.getPointerId(event.getActionIndex());
            Integer note = activePointerNotes.remove(pointerId);
            if (note != null) {
                sendNote(false, note);
                return true;
            }
        }

        boolean handled = data != null && data.handled;
        // Latency-critical order: the MIDI note goes out first; haptics and the overlay
        // redraw only after it.
        if (handled && data.sendMidi) {
            if (data.on) {
                activePointerNotes.put(event.getPointerId(event.getActionIndex()), data.code);
            }
            sendNote(data.on, data.code);
            if (data.on) {
                if (diagnostics != null) {
                    hapticStartNs = System.nanoTime();
                }
                performTapHapticFeedback(v);
                if (diagnostics != null) {
                    hapticEndNs = System.nanoTime();
                }
            }
        }
        if (action == MotionEvent.ACTION_DOWN || action == MotionEvent.ACTION_POINTER_DOWN) {
            invalidateOverlayIfChanged(v);
        }
        return handled;
    }

    private long lastOverlayState = Long.MIN_VALUE;

    /** Redraws the overlay only when the handler's targets or deadzone actually moved. */
    private void invalidateOverlayIfChanged(View v) {
        long state = handler.overlayState();
        if (state != lastOverlayState) {
            lastOverlayState = state;
            v.invalidate();
        }
    }

    private void performTapHapticFeedback(View view) {
        int feedbackConstant = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1
                ? HapticFeedbackConstants.KEYBOARD_TAP
                : HapticFeedbackConstants.VIRTUAL_KEY;
        view.performHapticFeedback(feedbackConstant);
    }

    private static final byte[] buffer = new byte[3];
    private boolean sendErrorReported;

    void sendNote(boolean on, int code) {
        boolean shouldSend = on ? noteTracker.noteOn(code) : noteTracker.noteOff(code);
        if (!shouldSend) {
            return;
        }
        sendMidiMessage(on, code);
    }

    private void sendMidiMessage(boolean on, int code) {
        if (on) {
            buffer[0] = (byte) (0x90 + (midiChannel - 1)); // note on
        } else {
            buffer[0] = (byte) (0x80 + (midiChannel - 1)); // note off
        }

        buffer[1] = (byte) code; // pitch is middle C
        buffer[2] = (byte) 127; // max velocity

        int offset = 0;
        try {
            // post is non-blocking
            if (diagnostics != null) {
                sendStartNs = System.nanoTime();
            }
            port.send(buffer, offset, 3);
            if (diagnostics != null) {
                sendEndNs = System.nanoTime();
                noteOnSentThisEvent = on;
            }
            if (on) {
                noteTracker.noteOnSent(code);
            } else {
                noteTracker.noteOffSent(code);
            }
        } catch (IOException e) {
            // Report once; a dead port would otherwise raise a toast on every tap.
            if (!sendErrorReported) {
                sendErrorReported = true;
                Log.e("KeypadActivity", "MIDI send failed", e);
                Toast.makeText(getApplicationContext(), "Error while transmitting data",
                        Toast.LENGTH_LONG).show();
            }
        }
    }

    private void releaseActivePointerNotes() {
        for (int note : activePointerNotes.values()) {
            sendNote(false, note);
        }
        activePointerNotes.clear();
        for (int note : noteTracker.pendingNoteOffs()) {
            sendMidiMessage(false, note);
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        gay.nihil.lena.midikeypad.databinding.ActivityKeypadBinding binding =
                ActivityKeypadBinding.inflate(getLayoutInflater());

        setContentView(binding.getRoot());
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            WindowInsetsController windowInsetsController =
                    Objects.requireNonNull(binding.fullscreenContent.getWindowInsetsController());

            windowInsetsController.hide(WindowInsets.Type.statusBars() |
                    WindowInsets.Type.navigationBars());
        }
        ActionBar actionBar = Objects.requireNonNull(getSupportActionBar());
        actionBar.hide();

        mode = getIntent().getIntExtra("mode", KeypadModes.MASTER);
        if (mode == KeypadModes.MASTER) {
            midiChannel = Math.max(1, Math.min(16, getIntent().getIntExtra("midiChannel", 3)));
        }

        if (getIntent().getBooleanExtra("orientation", false)) {
            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE);
        }

        Drawable drawable;
        switch (mode) {
            case KeypadModes.MASTER: {
                drawable = AppCompatResources.getDrawable(this, R.drawable.mode0);
                int keyCount = Math.max(MultiKeyMapping.MIN_KEYS,
                        Math.min(MultiKeyMapping.MAX_KEYS,
                                getIntent().getIntExtra("customKeyCount", MultiKeyMapping.MIN_KEYS)));
                int[] customNotes = getIntent().getIntArrayExtra("customNotes");
                if (customNotes == null || customNotes.length != keyCount) {
                    customNotes = new int[keyCount];
                    for (int i = 0; i < keyCount; i++) {
                        customNotes[i] = 60 + i;
                    }
                }
                handler = new MultiKeyKeypadHandler(binding.fullscreenContent, customNotes,
                        midiChannel, getIntent().getIntExtra("customDeadzonePercent", 8),
                        getIntent().getIntExtra("historySize", 12),
                        getIntent().getIntExtra("maxShiftPercent", 8),
                        getIntent().getIntExtra("customLayout", MultiKeyMapping.ADAPTIVE_LANES),
                        getIntent().getBooleanExtra("screenContextEnabled", true),
                        getIntent().getIntExtra("targetWidthPercent", 40));
                ((MultiKeyKeypadHandler) handler).setTouchFilter(
                        getIntent().getIntExtra("touchFilterMode", TouchShapeFilter.OFF),
                        getIntent().getIntExtra("touchFilterThreshold", 4));
                break;
            }
            case KeypadModes.LEGACY_OSU_STATIC:
            default:
                drawable = AppCompatResources.getDrawable(this, R.drawable.mode0);
                handler = new OsuStaticKeypadHandler(binding.fullscreenContent);
                break;
            case KeypadModes.LEGACY_OSU_DYNAMIC:
                drawable = AppCompatResources.getDrawable(this, R.drawable.mode1);
                handler = new OsuDynamicKeypadHandler(binding.fullscreenContent);
                break;
            case KeypadModes.LEGACY_MANIA:
                drawable = AppCompatResources.getDrawable(this, R.drawable.mode2);
                handler = new ManiaStaticKeypadHandler(binding.fullscreenContent);
                break;
            case KeypadModes.LEGACY_DEADZONE:
                drawable = AppCompatResources.getDrawable(this, R.drawable.mode0);
                handler = new OsuDeadzoneKeypadHandler(binding.fullscreenContent,
                        getIntent().getIntExtra("deadzonePercent", 8));
                break;
            case KeypadModes.LEGACY_ADAPTIVE_SPLIT:
                drawable = AppCompatResources.getDrawable(this, R.drawable.mode0);
                handler = new OsuAdaptiveSplitKeypadHandler(binding.fullscreenContent,
                        getIntent().getIntExtra("deadzonePercent", 8),
                        getIntent().getIntExtra("historySize", 12),
                        getIntent().getIntExtra("maxShiftPercent", 8),
                        getIntent().getIntExtra("adaptiveStrategy", AdaptiveSplitMapping.POSITION_HISTORY),
                        getIntent().getIntExtra("alternationIntervalMs", 200));
                break;
            case KeypadModes.LEGACY_ADAPTIVE_TARGETS:
                drawable = AppCompatResources.getDrawable(this, R.drawable.mode0);
                handler = new OsuAdaptiveTargetsKeypadHandler(binding.fullscreenContent,
                        getIntent().getIntExtra("deadzonePercent", 8),
                        getIntent().getIntExtra("targetWidthPercent", 40),
                        getIntent().getIntExtra("historySize", 12),
                        getIntent().getIntExtra("maxShiftPercent", 8),
                        getIntent().getIntExtra("adaptiveStrategy", AdaptiveSplitMapping.POSITION_HISTORY),
                        getIntent().getIntExtra("alternationIntervalMs", 200));
                break;
        }
        binding.fullscreenContent.setImageDrawable(drawable);
        binding.keypadOverlay.setHandler(handler);
        if (getIntent().getBooleanExtra("performanceHintEnabled", false)) {
            performanceHint = TouchPerformanceHint.create(this);
            if (performanceHint == null) {
                Toast.makeText(getApplicationContext(),
                        "Performance hint is not supported on this device",
                        Toast.LENGTH_LONG).show();
            }
        }
        if (getIntent().getBooleanExtra("diagnosticsEnabled", false)) {
            diagnostics = new TapDiagnostics(getExternalFilesDir("taplogs"), buildLogHeader());
            binding.keypadOverlay.setDiagnostics(diagnostics);
        }
        binding.keypadOverlay.setOnTouchListener(touchListener);

        MidiManager m = (MidiManager) this.getSystemService(Context.MIDI_SERVICE);

        MidiDeviceInfo info = getIntent().getParcelableExtra("device");

        MidiDeviceInfo.PortInfo[] portInfos = Objects.requireNonNull(info).getPorts();
        boolean inputPortFound = false;
        for (int j = 0; j < portInfos.length; j++) {
            String portName = portInfos[j].getName();
            if (portInfos[j].getType() == MidiDeviceInfo.PortInfo.TYPE_INPUT) {
                inputPortFound = true;
                int finalJ = j;
                m.openDevice(info, dev -> {
                    if (dev == null) {
                        Toast.makeText(getApplicationContext(), "Could not open device " + portName, Toast.LENGTH_LONG).show();
                        finish();
                    } else if (isFinishing() || isDestroyed()) {
                        closeDevice(dev);
                    } else {
                        MidiInputPort openedPort = dev.openInputPort(finalJ);
                        if (openedPort == null) {
                            closeDevice(dev);
                            Toast.makeText(getApplicationContext(),
                                    "Could not open MIDI input port " + portName,
                                    Toast.LENGTH_LONG).show();
                            finish();
                        } else {
                            port = openedPort;
                            device = dev;
                            if (diagnostics != null) {
                                diagnostics.comment("midi port open at uptimeNs="
                                        + System.nanoTime() + " device="
                                        + info.getProperties().getString("name"));
                            }
                        }
                    }
                }, new Handler(Looper.getMainLooper()));
                return;
            }
        }
        if (!inputPortFound) {
            Toast.makeText(getApplicationContext(),
                    "The selected MIDI device has no input port", Toast.LENGTH_LONG).show();
            finish();
        }
    }

    /** Settings and device facts for the tap log, as "# key=value" lines. */
    private String buildLogHeader() {
        StringBuilder sb = new StringBuilder();
        sb.append("# midi-keypad tap log v1\n");
        sb.append("# device=").append(Build.MANUFACTURER).append(' ').append(Build.MODEL)
                .append(" sdk=").append(Build.VERSION.SDK_INT).append('\n');
        sb.append("# mode=").append(mode).append('\n');
        sb.append("# performanceHint=").append(performanceHint != null).append('\n');
        sb.append("# nanosecondTimestamps=").append(TapDiagnostics.hasNanosecondTimestamps())
                .append('\n');
        sb.append("# midiChannel=").append(midiChannel).append('\n');
        Bundle extras = getIntent().getExtras();
        if (extras != null) {
            for (String key : new String[]{"customKeyCount", "customDeadzonePercent",
                    "deadzonePercent", "historySize", "maxShiftPercent", "customLayout",
                    "screenContextEnabled", "targetWidthPercent", "adaptiveStrategy",
                    "alternationIntervalMs", "orientation", "touchFilterMode",
                    "touchFilterThreshold"}) {
                if (extras.containsKey(key)) {
                    sb.append("# ").append(key).append('=').append(extras.get(key)).append('\n');
                }
            }
            int[] notes = extras.getIntArray("customNotes");
            if (notes != null) {
                sb.append("# customNotes=");
                for (int i = 0; i < notes.length; i++) {
                    sb.append(i == 0 ? "" : " ").append(notes[i]);
                }
                sb.append('\n');
            }
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && getDisplay() != null) {
            sb.append("# displayRefreshHz=").append(getDisplay().getRefreshRate()).append('\n');
        }
        return sb.toString();
    }

    private void closeDevice(MidiDevice midiDevice) {
        try {
            midiDevice.close();
        } catch (IOException e) {
            Log.e("KeypadActivity", "Failed to close MIDI device", e);
        }
    }

    @Override
    protected void onPause() {
        releaseActivePointerNotes();
        if (handler != null) {
            handler.cancelTouches();
        }
        if (diagnostics != null) {
            diagnostics.flush();
            Log.i("KeypadActivity", "Tap log: " + diagnostics.getFile());
        }
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        releaseActivePointerNotes();
        if (handler != null) {
            handler.cancelTouches();
        }
        if (diagnostics != null) {
            diagnostics.close();
        }
        if (performanceHint != null) {
            performanceHint.close();
        }
        if (diagnostics != null && diagnostics.getFile() != null) {
            Toast.makeText(getApplicationContext(), "Tap log saved: "
                    + diagnostics.getFile().getName(), Toast.LENGTH_LONG).show();
        }
        super.onDestroy();
        if (port != null) {
            try {
                port.close();
            } catch (IOException e) {
                Log.e("KeypadActivity", "Failed to close MIDI input port", e);
            }
        }
        if (device != null) {
            try {
                device.close();
            } catch (IOException e) {
                Log.e("KeypadActivity", "Failed to close MIDI device", e);
            }
        }
    }
}
