plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

android {
    namespace = "com.rift.music"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.rift.music"
        minSdk = 24
        targetSdk = 35
        versionCode = 80100
        versionName = "8.1.0"

        ndk {
            // Современные Android-смартфоны (64-bit ARM).
            // При необходимости эмулятора ПК можно добавить "x86_64".
            abiFilters += listOf("arm64-v8a")
        }
    }

    val ksPath = System.getenv("ANDROID_KEYSTORE_PATH")
    val ksPass = System.getenv("ANDROID_KEYSTORE_PASSWORD")
    val ksAlias = System.getenv("ANDROID_KEY_ALIAS")
    val ksKeyPass = System.getenv("ANDROID_KEY_PASSWORD")
    val hasReleaseKeystore = !ksPath.isNullOrBlank() &&
        !ksPass.isNullOrBlank() &&
        !ksAlias.isNullOrBlank() &&
        !ksKeyPass.isNullOrBlank() &&
        file(ksPath!!).exists()

    signingConfigs {
        if (hasReleaseKeystore) {
            create("release") {
                storeFile = file(ksPath!!)
                storePassword = ksPass
                keyAlias = ksAlias
                keyPassword = ksKeyPass
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            isShrinkResources = false
            signingConfig = if (hasReleaseKeystore) {
                signingConfigs.getByName("release")
            } else {
                // Фолбэк на debug-подпись, чтобы APK из GitHub Releases устанавливался сразу без доп. секретов
                signingConfigs.getByName("debug")
            }
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
}

chaquopy {
    defaultConfig {
        version = "3.12"
        val pyBin = System.getenv("CHAQUOPY_PYTHON")
        if (!pyBin.isNullOrBlank()) {
            buildPython(pyBin)
        }
        pip {
            install("flask>=3.0.0")
            install("waitress>=3.0.0")
            install("requests>=2.31.0")
            install("certifi>=2024.0.0")
            install("ytmusicapi>=1.8.0")
            install("yt-dlp>=2024.10.0")
            install("yandex-music>=2.2.0")
        }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.activity:activity-ktx:1.9.3")
    implementation("androidx.media:media:1.7.0")
    implementation("androidx.webkit:webkit:1.12.1")
}
