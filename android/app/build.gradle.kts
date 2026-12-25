plugins {
    alias(libs.plugins.android.application)
}

kotlin {
    jvmToolchain(21)
}

// -Psb.webdebug=true: allow Chrome DevTools on the WebView (tests only; off for real installs)
val webDebug = (findProperty("sb.webdebug") as String?) == "true"

// -Psb.updatesUrl=http://10.0.2.2:8000: take updates from a test server instead of GitHub
val testUpdatesUrl = findProperty("sb.updatesUrl") as String?

// Release version from the tag (scripts/release-apk.sh): -Psb.versionName=1.2.3 -Psb.versionCode=1002003.
// Release APKs are built unsigned and signed locally by that script; no key is used here.
val releaseVersionName = findProperty("sb.versionName") as String?
val releaseVersionCode = (findProperty("sb.versionCode") as String?)?.toInt()

android {
    namespace = "io.github.damarxrider.switchboard"
    compileSdk = libs.versions.android.compileSdk.get().toInt()

    defaultConfig {
        applicationId = "io.github.damarxrider.switchboard"
        minSdk = libs.versions.android.minSdk.get().toInt()
        targetSdk = libs.versions.android.targetSdk.get().toInt()
        versionCode = releaseVersionCode ?: 1
        versionName = releaseVersionName ?: "0.1.0-dev"
        buildConfigField("boolean", "WEB_DEBUG", webDebug.toString())
        buildConfigField("String", "UPDATES_URL", "\"${testUpdatesUrl ?: "https://github.com/daMarxrider/switchboard"}\"")
        manifestPlaceholders["cleartext"] = (testUpdatesUrl != null).toString()
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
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
    implementation(libs.material)
    implementation(libs.bouncycastle.prov)
    implementation(libs.bouncycastle.tls)
    testImplementation(libs.junit)
    // Android's org.json is only a stub in JVM unit tests.
    testImplementation(libs.orgjson)
}
