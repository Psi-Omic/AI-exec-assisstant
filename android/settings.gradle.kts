pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}
rootProject.name = "ExecAssistant"
include(
    ":app", ":core", ":data", ":domain",
    ":feature-auth", ":feature-home", ":feature-tasks", ":feature-calendar",
    ":feature-chat", ":feature-subscription", ":feature-settings",
)
