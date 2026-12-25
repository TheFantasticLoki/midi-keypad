package gay.nihil.lena.midikeypad;

import android.graphics.Canvas;
import android.view.MotionEvent;
import android.view.View;

public abstract class KeypadHandler {
    View view;

    public KeypadHandler(View view) {
        this.view = view;
    }

    public abstract KeypadData HandleMotionEvent(MotionEvent event);

    public void cancelTouches() {
    }

    public void drawOverlay(Canvas canvas, int width, int height, float density) {
    }

    /** Diagnostics only: why the last press was dropped, or null if unknown or accepted. */
    public String lastRejectReason() {
        return null;
    }

    /** Diagnostics only: a one-line snapshot of the handler's targets, or "" if none. */
    public String describeState() {
        return "";
    }
}

