package app.execassist.feature.auth

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import app.execassist.core.AppGraph
import app.execassist.core.LocalAppGraph
import app.execassist.core.io
import app.execassist.core.userMessage
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.util.TimeZone

data class AuthUiState(val busy: Boolean = false, val error: String? = null)

class AuthViewModel(private val graph: AppGraph) : ViewModel() {
    private val _state = MutableStateFlow(AuthUiState())
    val state = _state.asStateFlow()

    fun submit(register: Boolean, email: String, password: String, name: String) {
        if (email.isBlank() || password.isBlank()) { _state.update { it.copy(error = "Enter your email and password.") }; return }
        if (register && password.length < 10) { _state.update { it.copy(error = "Use at least 10 characters for your password.") }; return }
        _state.value = AuthUiState(busy = true)
        viewModelScope.launch {
            try {
                io {
                    if (register) graph.auth.register(email, password, name.ifBlank { null }, TimeZone.getDefault().id)
                    else graph.auth.login(email, password)
                }
                _state.value = AuthUiState()
                graph.onSignedIn()
            } catch (e: Exception) {
                _state.value = AuthUiState(error = e.userMessage())
            }
        }
    }
}

/** First launch: product intro and a plain Free vs Pro explanation. No purchase is required to sign up. */
@Composable
fun IntroScreen(onCreateAccount: () -> Unit, onSignIn: () -> Unit) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Spacer(Modifier.height(24.dp))
        Text("Your AI executive assistant", style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)
        Text("It plans your day around your calendar, checks in each morning and evening, keeps deadlines honest and " +
                "prepares you for meetings. Just tell it what you need to get done.", style = MaterialTheme.typography.bodyLarge)
        Spacer(Modifier.height(8.dp))
        Text("Free", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        Text("Tasks and projects (with limits), reminders, basic daily planning, today's calendar and a limited number of " +
                "AI messages each day.")
        Text("Pro (optional subscription)", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        Text("Morning and evening AI routines, advanced planning and calendar conflict checks, meeting preparation briefs, " +
                "long-term assistant memory and much higher limits. Prices are shown in the app before you buy; " +
                "you can stay on Free as long as you like.")
        Spacer(Modifier.height(16.dp))
        Button(onClick = onCreateAccount, modifier = Modifier.fillMaxWidth()) { Text("Create a free account") }
        OutlinedButton(onClick = onSignIn, modifier = Modifier.fillMaxWidth()) { Text("I already have an account") }
    }
}

@Composable
fun AuthScreen(register: Boolean, onSwitch: () -> Unit, onPrivacy: () -> Unit) {
    val graph = LocalAppGraph.current
    val vm: AuthViewModel = viewModel(factory = viewModelFactory { initializer { AuthViewModel(graph) } })
    val state by vm.state.collectAsStateWithLifecycle()
    var email by rememberSaveable { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var name by rememberSaveable { mutableStateOf("") }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Spacer(Modifier.height(24.dp))
        Text(if (register) "Create your account" else "Welcome back", style = MaterialTheme.typography.headlineSmall)
        if (register) OutlinedTextField(name, { name = it }, label = { Text("Name (optional)") }, singleLine = true,
            modifier = Modifier.fillMaxWidth())
        OutlinedTextField(email, { email = it }, label = { Text("Email") }, singleLine = true, modifier = Modifier.fillMaxWidth(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email))
        OutlinedTextField(password, { password = it }, label = { Text("Password") }, singleLine = true,
            visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth(),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
            supportingText = { if (register) Text("At least 10 characters") })
        state.error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        Button(onClick = { vm.submit(register, email, password, name) }, enabled = !state.busy, modifier = Modifier.fillMaxWidth()) {
            if (state.busy) CircularProgressIndicator(Modifier.height(20.dp)) else Text(if (register) "Create account" else "Sign in")
        }
        TextButton(onClick = onSwitch) { Text(if (register) "I already have an account" else "Create a new account") }
        if (register) TextButton(onClick = onPrivacy) { Text("How we handle your data (Privacy policy)") }
    }
}
