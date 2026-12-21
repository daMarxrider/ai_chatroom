package io.github.damarxrider.switchboard

import android.view.View
import android.view.WindowInsets

/** Android 15+ draws edge to edge: keep this view's content clear of the system bars and the keyboard. */
fun View.padForSystemBars() {
    val base = intArrayOf(paddingLeft, paddingTop, paddingRight, paddingBottom)
    setOnApplyWindowInsetsListener { v, insets ->
        val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime() or WindowInsets.Type.displayCutout())
        v.setPadding(base[0] + bars.left, base[1] + bars.top, base[2] + bars.right, base[3] + bars.bottom)
        WindowInsets.CONSUMED
    }
}
