package gay.nihil.lena.midikeypad;

import android.content.Context;
import android.graphics.Canvas;
import android.util.AttributeSet;
import android.view.View;

public class KeypadOverlayView extends View {
    private KeypadHandler handler;

    public KeypadOverlayView(Context context, AttributeSet attrs) {
        super(context, attrs);
    }

    private TapDiagnostics diagnostics;

    public void setDiagnostics(TapDiagnostics diagnostics) {
        this.diagnostics = diagnostics;
        invalidate();
    }

    public void setHandler(KeypadHandler handler) {
        this.handler = handler;
        invalidate();
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        if (handler != null) {
            handler.drawOverlay(canvas, getWidth(), getHeight(),
                    getResources().getDisplayMetrics().density);
        }
        if (diagnostics != null) {
            diagnostics.draw(canvas, getWidth(), getHeight(),
                    getResources().getDisplayMetrics().density);
        }
    }
}
