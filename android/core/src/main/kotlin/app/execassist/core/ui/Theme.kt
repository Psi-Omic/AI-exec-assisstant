package app.execassist.core.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** Brand colours used outside the Material scheme: gradients, stat chips, the voice orb. */
object Brand {
    val Indigo = Color(0xFF5B5BF7)
    val Violet = Color(0xFF9B4DFF)
    val Pink = Color(0xFFFF5C8A)
    val Coral = Color(0xFFFF8A4C)
    val Teal = Color(0xFF14C2A3)
    val Sky = Color(0xFF38A3FF)
    val Amber = Color(0xFFFFB020)

    /** The hero gradient behind the greeting and on the Talk button. */
    val hero = Brush.linearGradient(listOf(Indigo, Violet, Pink))
    val talk = Brush.horizontalGradient(listOf(Indigo, Violet))
    val evening = Brush.linearGradient(listOf(Color(0xFF3A2C8C), Violet, Coral))
    fun soft(c: Color) = c.copy(alpha = 0.14f)
}

private val Light = lightColorScheme(
    primary = Brand.Indigo, onPrimary = Color.White,
    primaryContainer = Color(0xFFE3E2FF), onPrimaryContainer = Color(0xFF14125C),
    secondary = Brand.Pink, onSecondary = Color.White,
    secondaryContainer = Color(0xFFFFE0E9), onSecondaryContainer = Color(0xFF5C0F27),
    tertiary = Brand.Teal, onTertiary = Color.White,
    tertiaryContainer = Color(0xFFD2F7EF), onTertiaryContainer = Color(0xFF00382E),
    background = Color(0xFFF6F5FF), onBackground = Color(0xFF1A1A2E),
    surface = Color.White, onSurface = Color(0xFF1A1A2E),
    surfaceVariant = Color(0xFFECEBFA), onSurfaceVariant = Color(0xFF5D5C78),
    outline = Color(0xFFC9C7E0),
    error = Color(0xFFE5394B), errorContainer = Color(0xFFFFE1E4), onErrorContainer = Color(0xFF5F0812),
)

private val Dark = darkColorScheme(
    primary = Color(0xFFA9A8FF), onPrimary = Color(0xFF1B1870),
    primaryContainer = Color(0xFF3B3AB8), onPrimaryContainer = Color(0xFFE3E2FF),
    secondary = Color(0xFFFF8FB0), onSecondary = Color(0xFF5C0F27),
    secondaryContainer = Color(0xFF7A2443), onSecondaryContainer = Color(0xFFFFE0E9),
    tertiary = Color(0xFF5BE3C8), onTertiary = Color(0xFF00382E),
    tertiaryContainer = Color(0xFF00594A), onTertiaryContainer = Color(0xFFD2F7EF),
    background = Color(0xFF0F0E1A), onBackground = Color(0xFFE8E6FF),
    surface = Color(0xFF1A1928), onSurface = Color(0xFFE8E6FF),
    surfaceVariant = Color(0xFF2A2940), onSurfaceVariant = Color(0xFFB9B7D6),
    outline = Color(0xFF4A4866),
    error = Color(0xFFFF7A86), errorContainer = Color(0xFF6B1520), onErrorContainer = Color(0xFFFFE1E4),
)

private val Type = Typography().let { t ->
    t.copy(
        headlineMedium = t.headlineMedium.copy(fontWeight = FontWeight.Bold, letterSpacing = (-0.5).sp),
        headlineSmall = t.headlineSmall.copy(fontWeight = FontWeight.Bold, letterSpacing = (-0.3).sp),
        titleLarge = t.titleLarge.copy(fontWeight = FontWeight.Bold),
        titleMedium = t.titleMedium.copy(fontWeight = FontWeight.SemiBold),
        labelLarge = t.labelLarge.copy(fontWeight = FontWeight.SemiBold),
    )
}

private val AppShapes = Shapes(
    small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(18.dp),
    large = RoundedCornerShape(26.dp),
)

/**
 * The app's own colourful palette. Dynamic (wallpaper) colour is off by default so the app looks the same, and as
 * bright, on every phone.
 */
@Composable
fun AppTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = if (isSystemInDarkTheme()) Dark else Light, typography = Type, shapes = AppShapes,
        content = content)
}
