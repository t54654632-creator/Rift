package com.rift.music

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.support.v4.media.MediaMetadataCompat
import android.support.v4.media.session.MediaSessionCompat
import android.support.v4.media.session.PlaybackStateCompat
import android.view.KeyEvent
import androidx.core.app.NotificationCompat
import androidx.media.app.NotificationCompat.MediaStyle
import androidx.media.session.MediaButtonReceiver
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.lang.ref.WeakReference
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference

class RiftPlaybackService : Service() {

    companion object {
        const val CHANNEL_ID = "rift_playback_channel"
        const val NOTIF_ID = 1001

        const val ACTION_START = "com.rift.music.action.START"
        const val ACTION_UPDATE_META = "com.rift.music.action.UPDATE_META"
        const val ACTION_CMD_PREV = "com.rift.music.action.PREV"
        const val ACTION_CMD_TOGGLE = "com.rift.music.action.TOGGLE"
        const val ACTION_CMD_NEXT = "com.rift.music.action.NEXT"
        const val ACTION_CMD_LIKE = "com.rift.music.action.LIKE"
        const val ACTION_CMD_DISLIKE = "com.rift.music.action.DISLIKE"
        const val ACTION_STOP = "com.rift.music.action.STOP"

        private const val CUSTOM_ACTION_LIKE = "com.rift.music.custom.LIKE"
        private const val CUSTOM_ACTION_DISLIKE = "com.rift.music.custom.DISLIKE"

        val serverPort = AtomicInteger(0)
        val serverError = AtomicReference<String?>(null)

        @Volatile
        private var serviceRef: WeakReference<RiftPlaybackService>? = null

        fun updateNowPlayingDirect(
            title: String,
            artist: String,
            album: String,
            cover: String,
            playing: Boolean,
            liked: Boolean,
            durationMs: Long,
            positionMs: Long
        ): Boolean {
            val svc = serviceRef?.get() ?: return false
            svc.mainHandler.post {
                svc.applyNowPlayingUpdate(title, artist, album, cover, playing, liked, durationMs, positionMs)
            }
            return true
        }
    }

    private val bgExecutor = Executors.newSingleThreadExecutor()
    private val artExecutor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())

    private lateinit var mediaSession: MediaSessionCompat
    private lateinit var audioManager: AudioManager
    private var wakeLock: PowerManager.WakeLock? = null

    private var curTitle: String = "Rift"
    private var curArtist: String = "Локальный плеер"
    private var curAlbum: String = ""
    private var curCoverUrl: String = ""
    private var curArtwork: Bitmap? = null
    private var curPlaying: Boolean = false
    private var curLiked: Boolean = false
    private var curDurationMs: Long = 0L
    private var curPositionMs: Long = 0L

    private var pausedByCallMode: Boolean = false
    private var noisyRegistered: Boolean = false
    private var screenRegistered: Boolean = false
    private var modeListener: Any? = null
    private var audioDeviceCallback: AudioDeviceCallback? = null

    private val pauseWakeLockReleaseRunnable = Runnable {
        if (!curPlaying) {
            releaseWakeLock()
        }
    }

    private val noisyReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action == AudioManager.ACTION_AUDIO_BECOMING_NOISY && curPlaying) {
                dispatchCommand("pause")
            }
        }
    }

    private val screenReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            val act = intent?.action ?: return
            if (act == Intent.ACTION_SCREEN_ON || act == Intent.ACTION_USER_PRESENT) {
                if (!mediaSession.isActive && (curPlaying || curTitle != "Rift")) {
                    mediaSession.isActive = true
                }
                updateMediaSessionState()
                refreshNotification()
                MainActivity.onScreenWake()
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        serviceRef = WeakReference(this)
        audioManager = getSystemService(Context.AUDIO_SERVICE) as AudioManager
        createNotificationChannel()
        initMediaSession()
        registerNoisyReceiver()
        registerScreenReceiver()
        registerAudioDeviceCallback()
        registerCallModeListener()
        startForegroundSafe(buildNotification())
        bootPythonServerAsync()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent != null) {
            if (intent.action == Intent.ACTION_MEDIA_BUTTON) {
                if (!handleMediaButtonIntent(intent)) {
                    MediaButtonReceiver.handleIntent(mediaSession, intent)
                }
                return START_STICKY
            }
            MediaButtonReceiver.handleIntent(mediaSession, intent)
            when (intent.action) {
                ACTION_CMD_PREV -> dispatchCommand("prev")
                ACTION_CMD_TOGGLE -> {
                    pausedByCallMode = false
                    dispatchCommand("toggle")
                }
                ACTION_CMD_NEXT -> dispatchCommand("next")
                ACTION_CMD_LIKE -> dispatchCommand("like")
                ACTION_CMD_DISLIKE -> dispatchCommand("dislike")
                ACTION_STOP -> {
                    stopCleanly()
                    return START_NOT_STICKY
                }
                ACTION_UPDATE_META -> {
                    applyNowPlayingUpdate(
                        title = intent.getStringExtra("title") ?: curTitle,
                        artist = intent.getStringExtra("artist") ?: curArtist,
                        album = intent.getStringExtra("album") ?: "",
                        newCover = intent.getStringExtra("cover") ?: "",
                        playing = intent.getBooleanExtra("playing", false),
                        liked = intent.getBooleanExtra("liked", curLiked),
                        durationMs = intent.getLongExtra("duration_ms", 0L),
                        positionMs = intent.getLongExtra("position_ms", 0L)
                    )
                }
                else -> {
                    if (serverPort.get() <= 0) {
                        bootPythonServerAsync()
                    }
                }
            }
        }
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun applyNowPlayingUpdate(
        title: String,
        artist: String,
        album: String,
        newCover: String,
        playing: Boolean,
        liked: Boolean,
        durationMs: Long,
        positionMs: Long
    ) {
        curTitle = title
        curArtist = artist
        curAlbum = album
        val wasPlaying = curPlaying
        curPlaying = playing
        curLiked = liked
        curDurationMs = durationMs
        curPositionMs = positionMs
        if (newCover != curCoverUrl) {
            curCoverUrl = newCover
            curArtwork = null
            if (newCover.startsWith("http://") || newCover.startsWith("https://") || newCover.startsWith("//") || newCover.startsWith("/")) {
                fetchCoverArtAsync(newCover)
            }
        }
        // Держим MediaSession активной и при паузе, чтобы экран блокировки и наушники всегда отзывались мгновенно
        if ((curPlaying || curTitle != "Rift") && !mediaSession.isActive) {
            mediaSession.isActive = true
        }
        if (curPlaying && !wasPlaying && isCallAudioMode()) {
            pausedByCallMode = true
            dispatchCommand("pause")
        }
        updateWakeLock(curPlaying)
        updateMediaSessionState()
        refreshNotification()
    }

    private fun registerScreenReceiver() {
        if (screenRegistered) return
        try {
            val filter = IntentFilter().apply {
                addAction(Intent.ACTION_SCREEN_ON)
                addAction(Intent.ACTION_USER_PRESENT)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                registerReceiver(screenReceiver, filter, Context.RECEIVER_EXPORTED)
            } else {
                registerReceiver(screenReceiver, filter)
            }
            screenRegistered = true
        } catch (_: Exception) {
        }
    }

    private fun unregisterScreenReceiver() {
        if (!screenRegistered) return
        try {
            unregisterReceiver(screenReceiver)
        } catch (_: Exception) {
        }
        screenRegistered = false
    }

    override fun onDestroy() {
        if (serviceRef?.get() === this) {
            serviceRef = null
        }
        mainHandler.removeCallbacks(pauseWakeLockReleaseRunnable)
        unregisterNoisyReceiver()
        unregisterScreenReceiver()
        unregisterAudioDeviceCallback()
        unregisterCallModeListener()
        releaseWakeLock()
        try {
            mediaSession.isActive = false
            mediaSession.release()
        } catch (_: Exception) {
        }
        bgExecutor.execute {
            try {
                if (Python.isStarted()) {
                    Python.getInstance().getModule("android_entry").callAttr("stop_server")
                }
            } catch (_: Exception) {
            }
        }
        bgExecutor.shutdown()
        artExecutor.shutdown()
        super.onDestroy()
    }

    private fun isHeadsetOrBluetoothDevice(type: Int): Boolean {
        if (type == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP ||
            type == AudioDeviceInfo.TYPE_WIRED_HEADSET ||
            type == AudioDeviceInfo.TYPE_WIRED_HEADPHONES ||
            type == AudioDeviceInfo.TYPE_USB_HEADSET
        ) {
            return true
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            if (type == AudioDeviceInfo.TYPE_BLE_HEADSET ||
                type == AudioDeviceInfo.TYPE_BLE_SPEAKER
            ) {
                return true
            }
        }
        return false
    }

    private fun registerAudioDeviceCallback() {
        if (audioDeviceCallback != null) return
        try {
            val cb = object : AudioDeviceCallback() {
                override fun onAudioDevicesRemoved(removedDevices: Array<out AudioDeviceInfo>) {
                    if (!curPlaying) return
                    val headsetRemoved = removedDevices.any { it.isSink && isHeadsetOrBluetoothDevice(it.type) }
                    if (headsetRemoved) {
                        val stillConnected = try {
                            audioManager.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
                                .any { isHeadsetOrBluetoothDevice(it.type) }
                        } catch (_: Exception) {
                            false
                        }
                        if (!stillConnected) {
                            dispatchCommand("pause")
                        }
                    }
                }
            }
            audioManager.registerAudioDeviceCallback(cb, mainHandler)
            audioDeviceCallback = cb
        } catch (_: Exception) {
        }
    }

    private fun unregisterAudioDeviceCallback() {
        try {
            audioDeviceCallback?.let { audioManager.unregisterAudioDeviceCallback(it) }
        } catch (_: Exception) {
        }
        audioDeviceCallback = null
    }

    private fun isCallAudioMode(): Boolean {
        val m = try {
            audioManager.mode
        } catch (_: Exception) {
            AudioManager.MODE_NORMAL
        }
        return m == AudioManager.MODE_RINGTONE ||
            m == AudioManager.MODE_IN_CALL ||
            m == AudioManager.MODE_IN_COMMUNICATION
    }

    private fun registerNoisyReceiver() {
        if (noisyRegistered) return
        try {
            val filter = IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                registerReceiver(noisyReceiver, filter, Context.RECEIVER_EXPORTED)
            } else {
                registerReceiver(noisyReceiver, filter)
            }
            noisyRegistered = true
        } catch (_: Exception) {
        }
    }

    private fun unregisterNoisyReceiver() {
        if (!noisyRegistered) return
        try {
            unregisterReceiver(noisyReceiver)
        } catch (_: Exception) {
        }
        noisyRegistered = false
    }

    private fun registerCallModeListener() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            try {
                val listener = AudioManager.OnModeChangedListener { mode ->
                    val inCall = mode == AudioManager.MODE_RINGTONE ||
                        mode == AudioManager.MODE_IN_CALL ||
                        mode == AudioManager.MODE_IN_COMMUNICATION
                    if (inCall) {
                        if (curPlaying) {
                            pausedByCallMode = true
                            dispatchCommand("pause")
                        }
                    } else if (pausedByCallMode) {
                        pausedByCallMode = false
                        dispatchCommand("play")
                    }
                }
                audioManager.addOnModeChangedListener(mainExecutor, listener)
                modeListener = listener
            } catch (_: Exception) {
            }
        }
    }

    private fun unregisterCallModeListener() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            try {
                val listener = modeListener as? AudioManager.OnModeChangedListener
                if (listener != null) {
                    audioManager.removeOnModeChangedListener(listener)
                }
            } catch (_: Exception) {
            }
            modeListener = null
        }
    }

    private fun stopCleanly() {
        releaseWakeLock()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun bootPythonServerAsync() {
        bgExecutor.execute {
            if (serverPort.get() > 0) return@execute
            try {
                serverError.set(null)
                if (!Python.isStarted()) {
                    Python.start(AndroidPlatform(applicationContext))
                }
                val py = Python.getInstance()
                val entry = py.getModule("android_entry")
                val port = entry.callAttr("start_server", filesDir.absolutePath, 8000).toInt()
                serverPort.set(port)
            } catch (t: Throwable) {
                serverError.set(t.message ?: t.toString())
            }
        }
    }

    private fun dispatchCommand(cmd: String, value: String? = null) {
        // 1. Мгновенная прямая доставка в WebView (работает за ~2мс даже при выключенном экране!)
        if (MainActivity.dispatchCommandToWebView(cmd, value)) {
            return
        }
        // 2. Резервный путь через очередь Python (если Activity пересоздаётся)
        bgExecutor.execute {
            try {
                if (Python.isStarted()) {
                    Python.getInstance().getModule("android_entry").callAttr("send_command", cmd)
                }
            } catch (_: Exception) {
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun extractKeyEvent(intent: Intent?): KeyEvent? {
        if (intent == null) return null
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            intent.getParcelableExtra(Intent.EXTRA_KEY_EVENT, KeyEvent::class.java)
        } else {
            intent.getParcelableExtra(Intent.EXTRA_KEY_EVENT)
        }
    }

    private fun handleMediaButtonIntent(mediaButtonEvent: Intent?): Boolean {
        val event = extractKeyEvent(mediaButtonEvent) ?: return false
        val cmd = when (event.keyCode) {
            KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE,
            KeyEvent.KEYCODE_HEADSETHOOK -> "toggle"
            KeyEvent.KEYCODE_MEDIA_PLAY -> "play"
            KeyEvent.KEYCODE_MEDIA_PAUSE,
            KeyEvent.KEYCODE_MEDIA_STOP -> "pause"
            KeyEvent.KEYCODE_MEDIA_NEXT -> "next"
            KeyEvent.KEYCODE_MEDIA_PREVIOUS -> "prev"
            else -> return false
        }
        if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0 && MainActivity.shouldAcceptMediaKey(event.keyCode)) {
            pausedByCallMode = false
            dispatchCommand(cmd)
        }
        return true
    }

    @Suppress("DEPRECATION")
    private fun initMediaSession() {
        val mbIntent = Intent(Intent.ACTION_MEDIA_BUTTON).setClass(this, RiftPlaybackService::class.java)
        val mbPi = PendingIntent.getService(
            this,
            99,
            mbIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        mediaSession = MediaSessionCompat(this, "RiftMediaSession").apply {
            setFlags(
                MediaSessionCompat.FLAG_HANDLES_MEDIA_BUTTONS or
                    MediaSessionCompat.FLAG_HANDLES_TRANSPORT_CONTROLS
            )
            setPlaybackToLocal(AudioManager.STREAM_MUSIC)
            setMediaButtonReceiver(mbPi)
            setCallback(object : MediaSessionCompat.Callback() {
                override fun onMediaButtonEvent(mediaButtonEvent: Intent?): Boolean {
                    if (handleMediaButtonIntent(mediaButtonEvent)) {
                        return true
                    }
                    return super.onMediaButtonEvent(mediaButtonEvent)
                }

                override fun onPlay() {
                    pausedByCallMode = false
                    dispatchCommand("play")
                }

                override fun onPause() {
                    pausedByCallMode = false
                    dispatchCommand("pause")
                }

                override fun onSkipToNext() {
                    dispatchCommand("next")
                }

                override fun onSkipToPrevious() {
                    dispatchCommand("prev")
                }

                override fun onSeekTo(pos: Long) {
                    dispatchCommand("seek", (pos / 1000.0).toString())
                }

                override fun onStop() {
                    dispatchCommand("pause")
                }

                override fun onCustomAction(action: String?, extras: Bundle?) {
                    when (action) {
                        CUSTOM_ACTION_LIKE -> dispatchCommand("like")
                        CUSTOM_ACTION_DISLIKE -> dispatchCommand("dislike")
                    }
                }
            }, mainHandler)
            isActive = true
        }
        updateMediaSessionState()
    }

    private fun updateMediaSessionState() {
        val stateCode = if (curPlaying) {
            PlaybackStateCompat.STATE_PLAYING
        } else {
            PlaybackStateCompat.STATE_PAUSED
        }
        val actions = PlaybackStateCompat.ACTION_PLAY or
            PlaybackStateCompat.ACTION_PAUSE or
            PlaybackStateCompat.ACTION_PLAY_PAUSE or
            PlaybackStateCompat.ACTION_SKIP_TO_NEXT or
            PlaybackStateCompat.ACTION_SKIP_TO_PREVIOUS or
            PlaybackStateCompat.ACTION_SEEK_TO or
            PlaybackStateCompat.ACTION_STOP

        val likeIcon = if (curLiked) {
            R.drawable.ic_heart_filled
        } else {
            R.drawable.ic_heart_outline
        }
        val likeLabel = if (curLiked) "Убрать лайк" else "Лайк"

        val stateBuilder = PlaybackStateCompat.Builder()
            .setActions(actions)
            .setState(stateCode, curPositionMs, if (curPlaying) 1.0f else 0.0f)
            .addCustomAction(
                PlaybackStateCompat.CustomAction.Builder(
                    CUSTOM_ACTION_DISLIKE,
                    "Дизлайк",
                    R.drawable.ic_heart_off
                ).build()
            )
            .addCustomAction(
                PlaybackStateCompat.CustomAction.Builder(
                    CUSTOM_ACTION_LIKE,
                    likeLabel,
                    likeIcon
                ).build()
            )

        mediaSession.setPlaybackState(stateBuilder.build())

        val metaBuilder = MediaMetadataCompat.Builder()
            .putString(MediaMetadataCompat.METADATA_KEY_TITLE, curTitle)
            .putString(MediaMetadataCompat.METADATA_KEY_ARTIST, curArtist)
            .putString(MediaMetadataCompat.METADATA_KEY_ALBUM, curAlbum)
            .putLong(MediaMetadataCompat.METADATA_KEY_DURATION, curDurationMs)
        curArtwork?.let {
            metaBuilder.putBitmap(MediaMetadataCompat.METADATA_KEY_ALBUM_ART, it)
        }
        mediaSession.setMetadata(metaBuilder.build())
    }

    private fun fetchCoverArtAsync(urlStr: String) {
        artExecutor.execute {
            try {
                val port = serverPort.get()
                val normalized = when {
                    urlStr.startsWith("/") && port > 0 -> "http://127.0.0.1:$port$urlStr"
                    urlStr.startsWith("//") -> "https:$urlStr"
                    else -> urlStr
                }
                val targetUrl = if (port > 0 && (normalized.contains("googleusercontent.com") || normalized.contains("ggpht.com") || normalized.contains("ytimg.com"))) {
                    "http://127.0.0.1:$port/api/img_proxy?url=" + java.net.URLEncoder.encode(normalized, "UTF-8")
                } else {
                    normalized
                }
                val conn = URL(targetUrl).openConnection() as HttpURLConnection
                conn.connectTimeout = 5000
                conn.readTimeout = 6000
                conn.instanceFollowRedirects = true
                conn.setRequestProperty("User-Agent", "RiftAndroid/8.2.22")
                if (conn.responseCode == 200) {
                    conn.inputStream.use { stream ->
                        val bmp = BitmapFactory.decodeStream(stream)
                        if (bmp != null && curCoverUrl == urlStr) {
                            curArtwork = bmp
                            updateMediaSessionState()
                            refreshNotification()
                        }
                    }
                }
                conn.disconnect()
            } catch (_: Exception) {
            }
        }
    }

    private fun updateWakeLock(playing: Boolean) {
        mainHandler.removeCallbacks(pauseWakeLockReleaseRunnable)
        if (playing) {
            if (wakeLock == null) {
                val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
                wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Rift::PlaybackWakeLock")
                wakeLock?.setReferenceCounted(false)
            }
            if (wakeLock?.isHeld == false) {
                wakeLock?.acquire(4 * 60 * 60 * 1000L)
            }
        } else {
            // 5-минутный буфер после паузы: Samsung One UI / Doze не заморозит WebView и сервер,
            // пока пользователь ставит на паузу и снимает с паузы на экране блокировки!
            mainHandler.postDelayed(pauseWakeLockReleaseRunnable, 5 * 60 * 1000L)
        }
    }

    private fun releaseWakeLock() {
        try {
            if (wakeLock?.isHeld == true) {
                wakeLock?.release()
            }
        } catch (_: Exception) {
        }
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "Воспроизведение Rift",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Управление воспроизведением музыки Rift в фоне"
                setShowBadge(false)
            }
            val nm = getSystemService(NotificationManager::class.java)
            nm?.createNotificationChannel(channel)
        }
    }

    private fun servicePendingIntent(action: String, reqCode: Int): PendingIntent {
        val intent = Intent(this, RiftPlaybackService::class.java).setAction(action)
        val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        return PendingIntent.getService(this, reqCode, intent, flags)
    }

    private fun buildNotification(): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val openPi = PendingIntent.getActivity(
            this,
            0,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val playPauseIcon = if (curPlaying) {
            android.R.drawable.ic_media_pause
        } else {
            android.R.drawable.ic_media_play
        }
        val playPauseLabel = if (curPlaying) "Пауза" else "Играть"
        val likeIcon = if (curLiked) {
            R.drawable.ic_heart_filled
        } else {
            R.drawable.ic_heart_outline
        }

        val builder = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(curTitle)
            .setContentText(curArtist)
            .setContentIntent(openPi)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setOnlyAlertOnce(true)
            .setOngoing(curPlaying)
            .addAction(
                R.drawable.ic_heart_off,
                "Дизлайк",
                servicePendingIntent(ACTION_CMD_DISLIKE, 5)
            )
            .addAction(
                android.R.drawable.ic_media_previous,
                "Назад",
                servicePendingIntent(ACTION_CMD_PREV, 1)
            )
            .addAction(
                playPauseIcon,
                playPauseLabel,
                servicePendingIntent(ACTION_CMD_TOGGLE, 2)
            )
            .addAction(
                android.R.drawable.ic_media_next,
                "Далее",
                servicePendingIntent(ACTION_CMD_NEXT, 3)
            )
            .addAction(
                likeIcon,
                if (curLiked) "Убрать лайк" else "Лайк",
                servicePendingIntent(ACTION_CMD_LIKE, 6)
            )
            .setStyle(
                MediaStyle()
                    .setMediaSession(mediaSession.sessionToken)
                    .setShowActionsInCompactView(1, 2, 3)
            )

        curArtwork?.let { builder.setLargeIcon(it) }
        return builder.build()
    }

    private fun startForegroundSafe(notification: Notification) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIF_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
            )
        } else {
            startForeground(NOTIF_ID, notification)
        }
    }

    private fun refreshNotification() {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.notify(NOTIF_ID, buildNotification())
    }
}
