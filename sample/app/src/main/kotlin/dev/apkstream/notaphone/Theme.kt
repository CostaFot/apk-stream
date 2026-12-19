package dev.apkstream.notaphone

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

val Mono = FontFamily.Monospace

// Colour bars, the test card's own palette at 75%.
val Bars = listOf(
  Color(0xFFC0C0C0), Color(0xFFC0C000), Color(0xFF00C0C0), Color(0xFF00C000),
  Color(0xFFC000C0), Color(0xFFC00000), Color(0xFF0000C0),
)

val Pass = Color(0xFF1F9D55)
val Fake = Color(0xFFD99A0B)
val None = Color(0xFFD64545)

fun Status.color(muted: Color) = when (this) {
  Status.PASS -> Pass
  Status.FAKE -> Fake
  Status.NONE -> None
  Status.UNTESTED -> muted
}

private val light = lightColorScheme(
  primary = Color(0xFF16181B),
  onPrimary = Color(0xFFF3F0E8),
  background = Color(0xFFF3F0E8),
  onBackground = Color(0xFF16181B),
  surface = Color(0xFFFBFAF6),
  onSurface = Color(0xFF16181B),
  surfaceVariant = Color(0xFFE7E2D6),
  onSurfaceVariant = Color(0xFF6A6760),
  outline = Color(0xFFCFC8B8),
  outlineVariant = Color(0xFFDDD7C9),
)

private val dark = darkColorScheme(
  primary = Color(0xFFE9E6DF),
  onPrimary = Color(0xFF0E0F11),
  background = Color(0xFF0E0F11),
  onBackground = Color(0xFFE9E6DF),
  surface = Color(0xFF16181B),
  onSurface = Color(0xFFE9E6DF),
  surfaceVariant = Color(0xFF22252A),
  onSurfaceVariant = Color(0xFF8B9098),
  outline = Color(0xFF30343A),
  outlineVariant = Color(0xFF262A2F),
)

private val type = Typography().run {
  copy(
    displaySmall = TextStyle(fontFamily = Mono, fontWeight = FontWeight.Bold, fontSize = 30.sp, letterSpacing = (-0.5).sp),
    titleMedium = TextStyle(fontFamily = Mono, fontWeight = FontWeight.Bold, fontSize = 17.sp),
    labelSmall = TextStyle(fontFamily = Mono, fontWeight = FontWeight.Medium, fontSize = 11.sp, letterSpacing = 0.6.sp),
    labelMedium = TextStyle(fontFamily = Mono, fontWeight = FontWeight.Medium, fontSize = 12.sp, letterSpacing = 0.4.sp),
    bodySmall = bodySmall.copy(fontSize = 13.sp, lineHeight = 18.sp),
  )
}

@Composable
fun NotAPhoneTheme(content: @Composable () -> Unit) {
  MaterialTheme(colorScheme = if (isSystemInDarkTheme()) dark else light, typography = type, content = content)
}
