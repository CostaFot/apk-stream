plugins {
  alias(libs.plugins.android.application)
  alias(libs.plugins.compose.compiler)
}

android {
  namespace = "dev.apkstream.notaphone"
  compileSdk = 37
  defaultConfig {
    applicationId = "dev.apkstream.notaphone"
    minSdk = 26
    targetSdk = 37
    versionCode = 1
    versionName = "1.0"
  }

  buildTypes {
    release {
      // A sample anyone can rebuild: signed with the debug key, but a real
      // release build (R8, not debuggable), so ART runs it at full speed.
      signingConfig = signingConfigs.getByName("debug")
      isMinifyEnabled = true
      isShrinkResources = true
      proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"))
    }
  }
  compileOptions {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
  }
  buildFeatures {
    compose = true
    aidl = false
    buildConfig = false
    shaders = false
  }
  // The app's own languages only: AndroidX brings ~80 more.
  androidResources {
    localeFilters += listOf("en", "de", "fr", "el", "es")
  }
  // Split by screen density (the icon is a drawable, not a mipmap, which
  // bundletool never splits), language and ABI (Compose's graphics-path has
  // native code), so the split set has parts to pick from.
  bundle {
    density { enableSplit = true }
    language { enableSplit = true }
  }
  packaging {
    resources {
      excludes += "/META-INF/{AL2.0,LGPL2.1}"
    }
  }
}

kotlin {
  jvmToolchain(17)
}

dependencies {
  implementation(platform(libs.androidx.compose.bom))
  implementation(libs.androidx.activity.compose)
  implementation(libs.androidx.compose.ui)
  implementation(libs.androidx.compose.material3)
}
