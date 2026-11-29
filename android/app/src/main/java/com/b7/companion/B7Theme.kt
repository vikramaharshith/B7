package com.b7.companion

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private val Night = darkColorScheme(
    primary = Color(0xFFCDBAFF), onPrimary = Color(0xFF291650),
    primaryContainer = Color(0xFF332651), onPrimaryContainer = Color(0xFFE9DEFF),
    secondary = Color(0xFFA3DFE9), onSecondary = Color(0xFF00363D),
    secondaryContainer = Color(0xFF1C343C), onSecondaryContainer = Color(0xFFC5F3FA),
    background = Color(0xFF0D0F15), onBackground = Color(0xFFF1EFF8),
    surface = Color(0xFF12151D), onSurface = Color(0xFFF1EFF8),
    surfaceContainer = Color(0xFF1B1F2B), surfaceContainerLow = Color(0xFF161924),
    surfaceContainerHigh = Color(0xFF242938), surfaceVariant = Color(0xFF262A38),
    onSurfaceVariant = Color(0xFFBEC2D3), outline = Color(0xFF8790A6), outlineVariant = Color(0xFF383F52),
    error = Color(0xFFFFB4BE), errorContainer = Color(0xFF4E222F), onErrorContainer = Color(0xFFFFD9DE),
)

private val Day = lightColorScheme(
    primary = Color(0xFF5F449C), onPrimary = Color.White,
    primaryContainer = Color(0xFFEDE4FF), onPrimaryContainer = Color(0xFF32205C),
    secondary = Color(0xFF165C69), onSecondary = Color.White,
    secondaryContainer = Color(0xFFD9F1F6), onSecondaryContainer = Color(0xFF193F47),
    background = Color(0xFFF6F6FB), onBackground = Color(0xFF181A24),
    surface = Color(0xFFFCFCFF), onSurface = Color(0xFF181A24),
    surfaceContainer = Color(0xFFEBECF4), surfaceContainerLow = Color(0xFFF0F0F8),
    surfaceContainerHigh = Color(0xFFE6E7F0), surfaceVariant = Color(0xFFECECF4),
    onSurfaceVariant = Color(0xFF464D60), outline = Color(0xFF6A7186), outlineVariant = Color(0xFFCDD0DE),
)

private val baseType = Typography()
private val B7Type = baseType.copy(
    headlineLarge = baseType.headlineLarge.copy(fontWeight = FontWeight.SemiBold, letterSpacing = (-0.8).sp),
    headlineSmall = baseType.headlineSmall.copy(fontWeight = FontWeight.SemiBold),
    titleLarge = baseType.titleLarge.copy(fontWeight = FontWeight.SemiBold),
    titleMedium = baseType.titleMedium.copy(fontWeight = FontWeight.SemiBold),
    bodyLarge = baseType.bodyLarge.copy(lineHeight = 25.sp),
    labelLarge = baseType.labelLarge.copy(fontWeight = FontWeight.SemiBold),
)

@Composable
internal fun B7Theme(dark: Boolean, content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = if (dark) Night else Day,
        typography = B7Type,
        shapes = Shapes(small = RoundedCornerShape(10.dp), medium = RoundedCornerShape(16.dp),
            large = RoundedCornerShape(22.dp), extraLarge = RoundedCornerShape(28.dp)),
        content = content,
    )
}

@Composable
internal fun ScreenTitle(title: String, supporting: String? = null) {
    Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
        Text(title, style = MaterialTheme.typography.headlineSmall, modifier = Modifier.semantics { heading() })
        if (supporting != null) Text(supporting, style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
internal fun Panel(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        color = MaterialTheme.colorScheme.surfaceContainerLow,
        shape = MaterialTheme.shapes.large,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp), content = content)
    }
}
