import java.net.URI

plugins {
    id("com.android.application")
}

val workspaceUrl = providers.gradleProperty("workspaceUrl")
    .orElse(providers.environmentVariable("WEB_APP_URL"))
    .orElse("https://ai-bot-web.onrender.com")
    .get()

val parsedWorkspaceUrl = URI(workspaceUrl)
require(parsedWorkspaceUrl.scheme == "https" && parsedWorkspaceUrl.host != null) {
    "workspaceUrl must be an HTTPS URL."
}
val escapedWorkspaceUrl = workspaceUrl
    .replace("\\", "\\\\")
    .replace("\"", "\\\"")
val appVersion = providers.gradleProperty("versionName").orElse("1.0.0").get()
val versionParts = appVersion.split(".").mapNotNull { it.toIntOrNull() }
require(versionParts.size == 3 && versionParts.all { it in 0..999 }) {
    "versionName must use MAJOR.MINOR.PATCH, with each part at most 999."
}
val appVersionCode = (
    versionParts[0] * 1_000_000
        + versionParts[1] * 1_000 + versionParts[2]
    )
val signingStore = System.getenv("ANDROID_KEYSTORE_PATH")
val signingStorePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")
val signingKeyAlias = System.getenv("ANDROID_KEY_ALIAS")
val signingKeyPassword = System.getenv("ANDROID_KEY_PASSWORD")
val releaseSigningConfigured = listOf(
    signingStore, signingStorePassword, signingKeyAlias, signingKeyPassword,
).all { !it.isNullOrBlank() }

android {
    namespace = "com.darshuraval.aiworkspace"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.darshuraval.aiworkspace"
        minSdk = 23
        targetSdk = 35
        versionCode = appVersionCode
        versionName = appVersion
        buildConfigField("String", "WEB_APP_URL", "\"$escapedWorkspaceUrl\"")
    }

    signingConfigs {
        if (releaseSigningConfigured) {
            create("release") {
                storeFile = file(signingStore!!)
                storePassword = signingStorePassword
                keyAlias = signingKeyAlias
                keyPassword = signingKeyPassword
            }
        }
    }

    buildTypes {
        release {
            if (releaseSigningConfigured) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
    }

    buildFeatures {
        buildConfig = true
    }
}
