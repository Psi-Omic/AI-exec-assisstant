package app.execassist.core.ui

import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext

private val Light = lightColorScheme(
    primary = Color(0xFF1F3A5F), onPrimary = Color.White,
    primaryContainer = Color(0xFFD6E3F7), onPrimaryContainer = Color(0xFF0B1D33),
    secondary = Color(0xFF3E6B5A), tertiary = Color(0xFF8A5A00),
    background = Color(0xFFF8F9FB), surface = Color.White,
)

private val Dark = darkColorScheme(
    primary = Color(0xFFA9C7F0), onPrimary = Color(0xFF0B1D33),
    primaryContainer = Color(0xFF2A4A73), onPrimaryContainer = Color(0xFFD6E3F7),
    secondary = Color(0xFFA5D0BD), tertiary = Color(0xFFF0C067),
)

@Composable
fun AppTheme(dynamicColor: Boolean = true, content: @Composable () -> Unit) {
    val dark = isSystemInDarkTheme()
    val context = LocalContext.current
    val scheme = when {
        dynamicColor && Build.VERSION.SDK_INT >= 31 -> if (dark) dynamicDarkColorScheme(context) else dynamicLightColorScheme(context)
        dark -> Dark
        else -> Light
    }
    MaterialTheme(colorScheme = scheme, content = content)
}
