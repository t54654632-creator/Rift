package com.rift.music

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.ViewGroup
import android.webkit.JavascriptInterface
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsControllerCompat
import org.json.JSONObject
import java.lang.ref.WeakReference

class MainActivity : AppCompatActivity() {

    companion object {
        @Volatile
        private var activeRef: WeakReference<MainActivity>? = null

        @Volatile
        private var lastMediaKeyCode: Int = -1

        @Volatile
        private var lastMediaKeyAtMs: Long = 0L

        fun shouldAcceptMediaKey(keyCode: Int): Boolean {
            val now = android.os.SystemClock.elapsedRealtime()
            if (keyCode == lastMediaKeyCode && (now - lastMediaKeyAtMs) < 160L) {
                return false
            }
            lastMediaKeyCode = keyCode
            lastMediaKeyAtMs = now
            return true
        }

        fun dispatchCommandToWebView(cmd: String, value: String? = null): Boolean {
            val act = activeRef?.get() ?: return false
            if (act.isFinishing || act.isDestroyed || !act.pageReady) return false
            act.runCommandInWebView(cmd, value)
            return true
        }
    }

    private lateinit var webView: WebView
    private lateinit var splashOverlay: LinearLayout
    private lateinit var splashStatus: TextView
    private val mainHandler = Handler(Looper.getMainLooper())
    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private var loadedUrl = false
    @Volatile
    var pageReady = false

    private val notifPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { /* optional */ }

    private val fileChooserLauncher = registerForActivityResult(
        ActivityResultContracts.GetContent()
    ) { uri: Uri? ->
        val cb = filePathCallback
        filePathCallback = null
        cb?.onReceiveValue(if (uri != null) arrayOf(uri) else emptyArray())
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        activeRef = WeakReference(this)
        volumeControlStream = AudioManager.STREAM_MUSIC

        WindowCompat.setDecorFitsSystemWindows(window, true)
        window.statusBarColor = Color.BLACK
        window.navigationBarColor = Color.BLACK
        WindowInsetsControllerCompat(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) {
                notifPermLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }

        val root = FrameLayout(this).apply {
            setBackgroundColor(Color.BLACK)
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        }

        webView = WebView(this).apply {
            setBackgroundColor(Color.BLACK)
            layoutParams = FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                databaseEnabled = true
                mediaPlaybackRequiresUserGesture = false
                allowFileAccess = true
                mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
                cacheMode = WebSettings.LOAD_NO_CACHE
                userAgentString = "$userAgentString RiftAndroid/8.2.11"
            }
            addJavascriptInterface(RiftAndroidBridge(), "RiftAndroid")
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(
                    view: WebView?,
                    request: WebResourceRequest?
                ): Boolean {
                    val uri = request?.url ?: return false
                    val host = uri.host ?: ""
                    if (host == "127.0.0.1" || host == "localhost") {
                        return false
                    }
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, uri))
                    } catch (_: Exception) {
                    }
                    return true
                }

                override fun onPageFinished(view: WebView?, url: String?) {
                    super.onPageFinished(view, url)
                    pageReady = true
                    splashOverlay.visibility = View.GONE
                }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onShowFileChooser(
                    webView: WebView?,
                    filePathCallback: ValueCallback<Array<Uri>>?,
                    fileChooserParams: FileChooserParams?
                ): Boolean {
                    this@MainActivity.filePathCallback?.onReceiveValue(null)
                    this@MainActivity.filePathCallback = filePathCallback
                    val accepts = fileChooserParams?.acceptTypes?.joinToString(",")?.lowercase() ?: ""
                    val mime = when {
                        accepts.contains("image") -> "image/*"
                        accepts.contains("json") -> "application/json"
                        else -> "*/*"
                    }
                    return try {
                        fileChooserLauncher.launch(mime)
                        true
                    } catch (_: Exception) {
                        this@MainActivity.filePathCallback = null
                        false
                    }
                }
            }
        }

        splashStatus = TextView(this).apply {
            text = "Запуск локального движка Rift..."
            setTextColor(Color.parseColor("#8F95A8"))
            textSize = 14f
            gravity = Gravity.CENTER
            setPadding(32, 24, 32, 0)
        }

        splashOverlay = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.BLACK)
            layoutParams = FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
            addView(TextView(this@MainActivity).apply {
                text = "RIFT"
                setTextColor(Color.parseColor("#00F5D4"))
                textSize = 34f
                gravity = Gravity.CENTER
                letterSpacing = 0.14f
                setPadding(0, 0, 0, 28)
            })
            addView(ProgressBar(this@MainActivity))
            addView(splashStatus)
        }

        root.addView(webView)
        root.addView(splashOverlay)
        setContentView(root)

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (!loadedUrl) {
                    moveTaskToBack(true)
                    return
                }
                webView.evaluateJavascript(
                    "window.riftHandleBack ? window.riftHandleBack() : false"
                ) { result ->
                    if (result != "true") {
                        // Сворачиваем приложение в фон — музыка продолжает играть!
                        moveTaskToBack(true)
                    }
                }
            }
        })

        val svcIntent = Intent(this, RiftPlaybackService::class.java).setAction(RiftPlaybackService.ACTION_START)
        ContextCompat.startForegroundService(this, svcIntent)
        pollServerReady()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val cmd = when (event.keyCode) {
            KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE,
            KeyEvent.KEYCODE_HEADSETHOOK -> "toggle"
            KeyEvent.KEYCODE_MEDIA_PLAY -> "play"
            KeyEvent.KEYCODE_MEDIA_PAUSE,
            KeyEvent.KEYCODE_MEDIA_STOP -> "pause"
            KeyEvent.KEYCODE_MEDIA_NEXT -> "next"
            KeyEvent.KEYCODE_MEDIA_PREVIOUS -> "prev"
            else -> null
        }
        if (cmd != null) {
            if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0 && shouldAcceptMediaKey(event.keyCode)) {
                runCommandInWebView(cmd, null)
            }
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    fun runCommandInWebView(cmd: String, value: String? = null) {
        mainHandler.post {
            if (isFinishing || isDestroyed || !pageReady) return@post
            try {
                webView.resumeTimers()
                val safeCmd = JSONObject.quote(cmd)
                val safeVal = if (value != null) JSONObject.quote(value) else "null"
                webView.evaluateJavascript(
                    "window.riftHandleNativeCommand && window.riftHandleNativeCommand($safeCmd, $safeVal);",
                    null
                )
            } catch (_: Exception) {
            }
        }
    }

    private fun pollServerReady() {
        val port = RiftPlaybackService.serverPort.get()
        if (port > 0) {
            if (!loadedUrl) {
                loadedUrl = true
                webView.loadUrl("http://127.0.0.1:$port/?android=1")
            }
            return
        }
        val err = RiftPlaybackService.serverError.get()
        if (!err.isNullOrBlank()) {
            splashStatus.text = "Ошибка запуска Python:\n$err"
            splashStatus.setTextColor(Color.parseColor("#FB7185"))
            return
        }
        mainHandler.postDelayed({ pollServerReady() }, 180L)
    }

    override fun onDestroy() {
        pageReady = false
        if (activeRef?.get() === this) {
            activeRef = null
        }
        mainHandler.removeCallbacksAndMessages(null)
        try {
            webView.destroy()
        } catch (_: Exception) {
        }
        super.onDestroy()
    }

    inner class RiftAndroidBridge {
        @JavascriptInterface
        fun updateNowPlaying(jsonStr: String) {
            try {
                val obj = JSONObject(jsonStr)
                val intent = Intent(this@MainActivity, RiftPlaybackService::class.java).apply {
                    action = RiftPlaybackService.ACTION_UPDATE_META
                    putExtra("title", obj.optString("title", "Rift"))
                    putExtra("artist", obj.optString("artist", ""))
                    putExtra("album", obj.optString("album", ""))
                    putExtra("cover", obj.optString("cover", ""))
                    putExtra("playing", obj.optBoolean("playing", false))
                    putExtra("liked", obj.optBoolean("liked", false))
                    putExtra("duration_ms", (obj.optDouble("duration", 0.0) * 1000.0).toLong())
                    putExtra("position_ms", (obj.optDouble("current_time", 0.0) * 1000.0).toLong())
                }
                startService(intent)
            } catch (_: Exception) {
            }
        }

        @JavascriptInterface
        fun shareExportedLibrary(jsonStr: String) {
            runOnUiThread {
                try {
                    val shareIntent = Intent(Intent.ACTION_SEND).apply {
                        type = "application/json"
                        putExtra(Intent.EXTRA_SUBJECT, "rift-library.json")
                        putExtra(Intent.EXTRA_TEXT, jsonStr)
                    }
                    startActivity(Intent.createChooser(shareIntent, "Сохранить базу Rift"))
                } catch (_: Exception) {
                }
            }
        }
    }
}
