plugins {
    alias(libs.plugins.kotlin.jvm)
}

kotlin { compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }

dependencies {
    api(project(":domain"))
    testImplementation(libs.junit)
}

tasks.test {
    // LiveBackendTest runs only when LIVE_API_URL points at a running backend.
    System.getenv("LIVE_API_URL")?.let { environment("LIVE_API_URL", it) }
}

java { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
