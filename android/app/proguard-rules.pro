# Keep JavascriptInterface methods used by Rift WebView
-keepclassmembers class com.rift.music.MainActivity$RiftAndroidBridge {
    @android.webkit.JavascriptInterface <methods>;
}
