plugins {
    alias(libs.plugins.android.application)
}

kotlin {
    jvmToolchain(21)
}

// The board's address; override with -Psb.url=https://host:port
val boardUrl = (findProperty("sb.url") as String?) ?: "https://192.168.1.10:666"
// -Psb.webdebug=true: allow Chrome DevTools on the WebView (tests only; off for real installs)
val webDebug = (findProperty("sb.webdebug") as String?) == "true"

android {
    namespace = "io.github.damarxrider.switchboard"
    compileSdk = libs.versions.android.compileSdk.get().toInt()

    defaultConfig {
        applicationId = "io.github.damarxrider.switchboard"
        minSdk = libs.versions.android.minSdk.get().toInt()
        targetSdk = libs.versions.android.targetSdk.get().toInt()
        versionCode = 1
        versionName = "0.1.0"
        buildConfigField("String", "BOARD_URL", "\"$boardUrl\"")
        buildConfigField("boolean", "WEB_DEBUG", webDebug.toString())
    }

    buildFeatures {
        buildConfig = true
    }

    packaging {
        // The BouncyCastle jars each carry the same license and OSGi metadata.
        resources.pickFirsts += setOf("META-INF/LICENSE.md", "META-INF/LICENSE.txt", "META-INF/NOTICE.md")
        resources.excludes += setOf("META-INF/versions/**/OSGI-INF/**", "META-INF/*.SF", "META-INF/*.DSA", "META-INF/*.RSA")
    }
}

dependencies {
    implementation(libs.androidx.core)
    implementation(libs.bouncycastle.prov)
    implementation(libs.bouncycastle.tls)
    testImplementation(libs.junit)
    // Android's org.json is only a stub in JVM unit tests.
    testImplementation(libs.orgjson)
}
