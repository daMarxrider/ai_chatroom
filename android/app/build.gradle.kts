plugins {
    alias(libs.plugins.android.application)
}

kotlin {
    jvmToolchain(21)
}

// -Psb.webdebug=true: allow Chrome DevTools on the WebView (tests only; off for real installs)
val webDebug = (findProperty("sb.webdebug") as String?) == "true"

// Release signing from the environment, so no key or password is ever in the repo:
// SB_KEYSTORE (path), SB_KEYSTORE_TYPE (optional, e.g. PKCS12), SB_STORE_PASSWORD, SB_KEY_ALIAS,
// SB_KEY_PASSWORD. Without SB_KEYSTORE a release build is left unsigned.
val releaseKeystore = System.getenv("SB_KEYSTORE")?.takeIf { it.isNotBlank() }?.let { file(it) }

android {
    namespace = "io.github.damarxrider.switchboard"
    compileSdk = libs.versions.android.compileSdk.get().toInt()

    defaultConfig {
        applicationId = "io.github.damarxrider.switchboard"
        minSdk = libs.versions.android.minSdk.get().toInt()
        targetSdk = libs.versions.android.targetSdk.get().toInt()
        versionCode = 1
        versionName = "0.1.0"
        buildConfigField("boolean", "WEB_DEBUG", webDebug.toString())
    }

    signingConfigs {
        if (releaseKeystore != null) {
            create("release") {
                storeFile = releaseKeystore
                System.getenv("SB_KEYSTORE_TYPE")?.takeIf { it.isNotBlank() }?.let { storeType = it }
                storePassword = System.getenv("SB_STORE_PASSWORD")
                keyAlias = System.getenv("SB_KEY_ALIAS")
                keyPassword = System.getenv("SB_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            if (releaseKeystore != null) signingConfig = signingConfigs.getByName("release")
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
