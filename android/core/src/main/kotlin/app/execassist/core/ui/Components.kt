package app.execassist.core.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import app.execassist.domain.AppError

@Composable
fun Loading(modifier: Modifier = Modifier) {
    Box(modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
}

@Composable
fun SectionCard(title: String, modifier: Modifier = Modifier, action: (@Composable () -> Unit)? = null,
                content: @Composable () -> Unit) {
    Card(modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.weight(1f))
                action?.invoke()
            }
            content()
        }
    }
}

/**
 * Error display. Pro gates and plan limits get a neutral explanation and an optional upgrade
 * link - never a blocking or deceptive prompt.
 */
@Composable
fun ErrorBanner(error: Throwable?, onDismiss: () -> Unit, onUpgrade: (() -> Unit)? = null, onRetry: (() -> Unit)? = null) {
    if (error == null) return
    val app = error as? AppError
    val upgradable = app != null && (app.isProRequired || app.code == "limit_reached" || app.code == "ai_limit_reached")
    Surface(color = MaterialTheme.colorScheme.errorContainer, modifier = Modifier.fillMaxWidth().padding(16.dp, 8.dp),
        shape = MaterialTheme.shapes.medium) {
        Column(Modifier.padding(12.dp)) {
            Text(if (app?.isProRequired == true) "This is a Pro feature." else (error.message ?: "Something went wrong."),
                color = MaterialTheme.colorScheme.onErrorContainer)
            Row {
                if (upgradable && onUpgrade != null) TextButton(onClick = onUpgrade) { Text("See Pro") }
                if (onRetry != null && app?.isOffline == true) TextButton(onClick = onRetry) { Text("Retry") }
                Spacer(Modifier.weight(1f))
                TextButton(onClick = onDismiss) { Text("Dismiss") }
            }
        }
    }
}

@Composable
fun ProBadge() {
    AssistChip(onClick = {}, label = { Text("Pro") }, enabled = false)
}

@Composable
fun EmptyState(text: String, modifier: Modifier = Modifier) {
    Text(text, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = modifier.padding(8.dp))
}

@Composable
fun LabelValue(label: String, value: String) {
    Row(Modifier.fillMaxWidth()) {
        Text(label, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.width(120.dp))
        Text(value, style = MaterialTheme.typography.bodyMedium)
    }
}
