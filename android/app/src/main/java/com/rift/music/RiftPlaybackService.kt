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
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.os.PowerManager
import android.support.v4.media.MediaMetadataCompat
import android.support.v4.media.session.MediaSessionCompat
import android.support.v4.media.session.PlaybackStateCompat
import androidx.core.app.NotificationCompat
import androidx.media.app.NotificationCompat.MediaStyle
import androidx.media.session.MediaButtonReceiver
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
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
    }

    private val bgExecutor = Executors.newSingleThreadExecutor()
    private val artExecutor = Executors.newSingleThreadExecutor()

    private lateinit var mediaSession: MediaSessionCompat
    private lateinit var audioManager: AudioManager
    private var focusRequest: AudioFocusRequest? = null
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

    private var pausedByFocusLoss: Boolean = false
    private var pausedByCallMode: Boolean = false
    private var noisyRegistered: Boolean = false
    private var modeListener: Any? = null

    private val noisyReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action == AudioManager.ACTION_AUDIO_BECOMING_NOISY && curPlaying) {
                dispatchCommand("pause")
            }
        }
    }

    private val audioFocusListener = AudioManager.OnAudioFocusChangeListener { focusChange ->
        when (focusChange) {
            AudioManager.AUDIOFOCUS_LOSS -> {
                pausedByFocusLoss = false
                if (curPlaying) dispatchCommand("pause")
            }
            AudioManager.AUDIOFOCUS_LOSS_TRANSIENT,
            AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK -> {
                if (curPlaying) {
                    pausedByFocusLoss = true
                    dispatchCommand("pause")
                }
            }
            AudioManager.AUDIOFOCUS_GAIN -> {
                if (pausedByFocusLoss && !isCallAudioMode()) {
                    pausedByFocusLoss = false
                    dispatchCommand("play")
                }
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        audioManager = getSystemService(Context.AUDIO_SERVICE) as AudioManager
        createNotificationChannel()
        initMediaSession()
        registerNoisyReceiver()
        registerCallModeListener()
        startForegroundSafe(buildNotification())
        bootPythonServerAsync()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent != null) {
            MediaButtonReceiver.handleIntent(mediaSession, intent)
            when (intent.action) {
                ACTION_CMD_PREV -> dispatchCommand("prev")
                ACTION_CMD_TOGGLE -> {
                    pausedByFocusLoss = false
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
                    curTitle = intent.getStringExtra("title") ?: curTitle
                    curArtist = intent.getStringExtra("artist") ?: curArtist
                    curAlbum = intent.getStringExtra("album") ?: ""
                    val wasPlaying = curPlaying
                    curPlaying = intent.getBooleanExtra("playing", false)
                    curLiked = intent.getBooleanExtra("liked", curLiked)
                    curDurationMs = intent.getLongExtra("duration_ms", 0L)
                    curPositionMs = intent.getLongExtra("position_ms", 0L)
                    val newCover = intent.getStringExtra("cover") ?: ""
                    if (newCover != curCoverUrl) {
                        curCoverUrl = newCover
                        curArtwork = null
                        if (newCover.startsWith("http://") || newCover.startsWith("https://")) {
                            fetchCoverArtAsync(newCover)
                        }
                    }
                    if (curPlaying && !wasPlaying) {
                        if (isCallAudioMode()) {
                            pausedByCallMode = true
                            dispatchCommand("pause")
                        } else {
                            requestAudioFocusSafe()
                        }
                    }
                    updateWakeLock(curPlaying)
                    updateMediaSessionState()
                    refreshNotification()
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

    override fun onDestroy() {
        unregisterNoisyReceiver()
        unregisterCallModeListener()
        abandonAudioFocusSafe()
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
                registerReceiver(noisyReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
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

    @Suppress("DEPRECATION")
    private fun requestAudioFocusSafe() {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                val attrs = AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                    .build()
                val req = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                    .setAudioAttributes(attrs)
                    .setAcceptsDelayedFocusGain(true)
                    .setOnAudioFocusChangeListener(audioFocusListener)
                    .build()
                focusRequest = req
                audioManager.requestAudioFocus(req)
            } else {
                audioManager.requestAudioFocus(
                    audioFocusListener,
                    AudioManager.STREAM_MUSIC,
                    AudioManager.AUDIOFOCUS_GAIN
                )
            }
        } catch (_: Exception) {
        }
    }

    @Suppress("DEPRECATION")
    private fun abandonAudioFocusSafe() {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                focusRequest?.let { audioManager.abandonAudioFocusRequest(it) }
                focusRequest = null
            } else {
                audioManager.abandonAudioFocus(audioFocusListener)
            }
        } catch (_: Exception) {
        }
    }

    private fun stopCleanly() {
        abandonAudioFocusSafe()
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

    private fun dispatchCommand(cmd: String) {
        bgExecutor.execute {
            try {
                if (Python.isStarted()) {
                    Python.getInstance().getModule("android_entry").callAttr("send_command", cmd)
                }
            } catch (_: Exception) {
            }
        }
    }

    private fun initMediaSession() {
        mediaSession = MediaSessionCompat(this, "RiftMediaSession").apply {
            setCallback(object : MediaSessionCompat.Callback() {
                override fun onPlay() {
                    pausedByFocusLoss = false
                    pausedByCallMode = false
                    dispatchCommand("play")
                }

                override fun onPause() {
                    pausedByFocusLoss = false
                    pausedByCallMode = false
                    dispatchCommand("pause")
                }

                override fun onSkipToNext() {
                    dispatchCommand("next")
                }

                override fun onSkipToPrevious() {
                    dispatchCommand("prev")
                }

                override fun onStop() {
                    stopCleanly()
                }

                override fun onCustomAction(action: String?, extras: Bundle?) {
                    when (action) {
                        CUSTOM_ACTION_LIKE -> dispatchCommand("like")
                        CUSTOM_ACTION_DISLIKE -> dispatchCommand("dislike")
                    }
                }
            })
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
            PlaybackStateCompat.ACTION_STOP

        val likeIcon = if (curLiked) {
            android.R.drawable.btn_star_big_on
        } else {
            android.R.drawable.btn_star_big_off
        }
        val likeLabel = if (curLiked) "Убрать лайк" else "Лайк"

        val stateBuilder = PlaybackStateCompat.Builder()
            .setActions(actions)
            .setState(stateCode, curPositionMs, if (curPlaying) 1.0f else 0.0f)
            .addCustomAction(
                PlaybackStateCompat.CustomAction.Builder(
                    CUSTOM_ACTION_DISLIKE,
                    "Дизлайк",
                    android.R.drawable.ic_delete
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
                val conn = URL(urlStr).openConnection() as HttpURLConnection
                conn.connectTimeout = 5000
                conn.readTimeout = 5000
                conn.instanceFollowRedirects = true
                conn.setRequestProperty("User-Agent", "RiftAndroid/8.2")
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
            releaseWakeLock()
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
            android.R.drawable.btn_star_big_on
        } else {
            android.R.drawable.btn_star_big_off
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
                android.R.drawable.ic_delete,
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
