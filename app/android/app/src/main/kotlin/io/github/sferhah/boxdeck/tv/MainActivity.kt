package io.github.sferhah.boxdeck.tv

import android.app.UiModeManager
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.WindowManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    private var players = emptyList<Players>()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // With a keyboard, Android would draw a line around the whole app: it shows itself where the focus is
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) findViewById<View>(FLUTTER_VIEW_ID)?.defaultFocusHighlightEnabled = false
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        val messenger = flutterEngine.dartExecutor.binaryMessenger
        players = listOf(
            Players(messenger, "boxdeck/exo") { Exo(applicationContext, flutterEngine.renderer, it) },
            Players(messenger, "boxdeck/vlc") { Vlc(applicationContext, flutterEngine.renderer, it) },
        )
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "boxdeck/screen").setMethodCallHandler { call, result ->
            if (call.method == "tv") return@setMethodCallHandler result.success(isTelevision())
            if (call.method == "browse") return@setMethodCallHandler result.success(browse(call.arguments as String))
            if (call.method != "awake") return@setMethodCallHandler result.notImplemented()
            // the screen stays on while a channel plays
            if (call.arguments == true) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            result.success(null)
        }
    }

    override fun cleanUpFlutterEngine(flutterEngine: FlutterEngine) {
        players.forEach { it.close() }
        players = emptyList()
        super.cleanUpFlutterEngine(flutterEngine)
    }

    /** Whether something could open it. */
    private fun browse(page: String) = try {
        startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(page)))
        true
    } catch (e: ActivityNotFoundException) {
        false
    }

    private fun isTelevision() =
        (getSystemService(Context.UI_MODE_SERVICE) as UiModeManager).currentModeType == Configuration.UI_MODE_TYPE_TELEVISION ||
            packageManager.hasSystemFeature(PackageManager.FEATURE_LEANBACK)
}