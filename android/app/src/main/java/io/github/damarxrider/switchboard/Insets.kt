package io.github.damarxrider.switchboard

import android.view.View
import android.view.WindowInsets

private val EDGES = WindowInsets.Type.systemBars() or WindowInsets.Type.ime() or WindowInsets.Type.displayCutout()

/** Android 15+ draws edge to edge: keep this view's content clear of the system bars and the keyboard. */
fun View.padForSystemBars() {
    val base = intArrayOf(paddingLeft, paddingTop, paddingRight, paddingBottom)
    setOnApplyWindowInsetsListener { v, insets ->
        val bars = insets.getInsets(EDGES)
        v.setPadding(base[0] + bars.left, base[1] + bars.top, base[2] + bars.right, base[3] + bars.bottom)
        WindowInsets.CONSUMED
    }
}

/**
 * The same for a [bar] and a [body] of different colours, stacked in this view: each pads its own
 * content, so its colour runs on under the system bar next to it.
 */
fun View.padForSystemBars(bar: View, body: View) {
    setOnApplyWindowInsetsListener { _, insets ->
        val bars = insets.getInsets(EDGES)
        bar.setPadding(bars.left, bars.top, bars.right, 0)
        body.setPadding(bars.left, 0, bars.right, bars.bottom)
        WindowInsets.CONSUMED
    }
}
