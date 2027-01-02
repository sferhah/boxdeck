import java.util.Properties

plugins {
    id("com.android.application")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

val uploadKey = File(System.getProperty("user.home"), "boxdeck-android-key/key.properties")

android {
    namespace = "io.github.sferhah.boxdeck.tv"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    externalNativeBuild {
        cmake {
            path = file("src/main/cpp/CMakeLists.txt")
        }
    }

    defaultConfig {
        applicationId = "io.github.sferhah.boxdeck.tv"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        // Uses the version code from pubspec.yaml. When using split APKs, 1000 * ABI_VERSION
        // is added automatically by Flutter. (https://developer.android.com/studio/build/configure-apk-splits#configure-APK-versions)
        // You can force using the value of versionCode by specifying the `-P force-version-code-ignoring-abi=true`
        // flag during build.
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    // Google Play's upload key: outside the repository, which is public. Without it (anyone else's computer), the debug key.
    if (uploadKey.isFile) {
        val key = Properties().apply { uploadKey.inputStream().use { load(it) } }
        signingConfigs.create("upload") {
            storeFile = uploadKey.resolveSibling(key.getProperty("storeFile"))
            storePassword = key.getProperty("storePassword")
            keyAlias = key.getProperty("keyAlias")
            keyPassword = key.getProperty("keyPassword")
        }
    }

    // fvp and VLC each bring the same C++ library
    packaging {
        jniLibs.pickFirsts += "**/libc++_shared.so"
        // VLC's package has every processor's files, 45 MB each: only those the app is built for
        val built = (findProperty("target-platform") as String?)?.split(",")
        mapOf("android-arm" to "armeabi-v7a", "android-arm64" to "arm64-v8a", "android-x86" to "x86", "android-x64" to "x86_64").forEach { (platform, folder) ->
            if (built != null && platform !in built) jniLibs.excludes += "lib/$folder/**"
        }
    }

    buildTypes {
        release {
            signingConfig = signingConfigs.findByName("upload") ?: signingConfigs.getByName("debug")
        }
    }
}

dependencies {
    // ExoPlayer (Exo.kt): the version that video_player_android, which comes with fvp, brings in anyway
    implementation("androidx.media3:media3-exoplayer:1.9.2")
    implementation("androidx.media3:media3-exoplayer-hls:1.9.2")
    // VLC (Vlc.kt), LGPL 2.1; version 4 is a preview
    implementation("org.videolan.android:libvlc-all:3.7.8")
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}
