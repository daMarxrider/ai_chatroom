package io.github.damarxrider.switchboard

import android.view.View
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat

private val EDGES = WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime() or WindowInsetsCompat.Type.displayCutout()

/** Android 15+ draws edge to edge: keep this view's content clear of the system bars and the keyboard. */
fun View.padForSystemBars() {
    val base = intArrayOf(paddingLeft, paddingTop, paddingRight, paddingBottom)
    ViewCompat.setOnApplyWindowInsetsListener(this) { v, insets ->
        val bars = insets.getInsets(EDGES)
        v.setPadding(base[0] + bars.left, base[1] + bars.top, base[2] + bars.right, base[3] + bars.bottom)
        WindowInsetsCompat.CONSUMED
    }
}

/**
 * The same for a [bar] and a [body] of different colours, stacked in this view: each pads its own
 * content, so its colour runs on under the system bar next to it.
 */
fun View.padForSystemBars(bar: View, body: View) {
    ViewCompat.setOnApplyWindowInsetsListener(this) { _, insets ->
        val bars = insets.getInsets(EDGES)
        bar.setPadding(bars.left, bars.top, bars.right, 0)
        body.setPadding(bars.left, 0, bars.right, bars.bottom)
        WindowInsetsCompat.CONSUMED
    }
}
