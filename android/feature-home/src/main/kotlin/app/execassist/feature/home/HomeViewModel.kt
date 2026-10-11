package app.execassist.feature.home

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import app.execassist.core.AppGraph
import app.execassist.core.io
import app.execassist.domain.Features
import app.execassist.domain.PlanProposal
import app.execassist.domain.PlanSelection
import app.execassist.domain.RescheduleSuggestion
import app.execassist.domain.ReviewEntry
import app.execassist.domain.SubmitReviewUseCase
import app.execassist.domain.TaskItem
import app.execassist.domain.Today
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class HomeState(
    val loading: Boolean = true,
    val today: Today? = null,
    val features: Features? = null,
    val openTasks: List<TaskItem> = emptyList(),
    val proposal: PlanProposal? = null,
    val suggestions: List<RescheduleSuggestion> = emptyList(),
    val busy: Boolean = false,
    val message: String? = null,
    val error: Throwable? = null,
)

class HomeViewModel(private val graph: AppGraph) : ViewModel() {
    private val _state = MutableStateFlow(HomeState())
    val state = _state.asStateFlow()

    init { refresh() }

    fun refresh() = viewModelScope.launch {
        _state.update { it.copy(loading = it.today == null, error = null) }
        try {
            val (today, features, open) = io { Triple(graph.planning.today(), graph.subscriptions.features(), graph.tasks.list()) }
            _state.update { it.copy(loading = false, today = today, features = features, openTasks = open) }
        } catch (e: Exception) {
            _state.update { it.copy(loading = false, error = e) }
        }
    }

    fun dismiss() = _state.update { it.copy(error = null, message = null) }

    /** Free "basic planning": deterministic scheduler, no AI. */
    fun propose(selections: List<PlanSelection>) = perform { graph.planning.propose(selections).also { p -> _state.update { it.copy(proposal = p) } } }

    fun confirm() {
        val p = _state.value.proposal ?: return
        perform { graph.planning.confirm(p); _state.update { it.copy(proposal = null, message = "Plan saved.") }; refreshNow() }
    }

    fun discardProposal() = _state.update { it.copy(proposal = null) }

    fun review(entries: List<ReviewEntry>) = perform {
        val r = SubmitReviewUseCase(graph.planning)(entries)
        _state.update { it.copy(suggestions = r.suggestions, message = "Review saved.") }
        refreshNow()
    }

    fun acceptReschedule(s: List<RescheduleSuggestion>) = perform {
        s.groupBy { it.suggestedDate }.forEach { (date, items) -> graph.planning.reschedule(items.map { it.task }, date, null) }
        _state.update { it.copy(suggestions = emptyList(), message = "Moved to your next workday. Deadlines unchanged.") }
        refreshNow()
    }

    fun dismissSuggestions() = _state.update { it.copy(suggestions = emptyList()) }

    private fun refreshNow() {
        val t = graph.planning.today()
        _state.update { it.copy(today = t) }
    }

    private fun perform(block: () -> Unit) = viewModelScope.launch {
        _state.update { it.copy(busy = true, error = null) }
        try { io(block) } catch (e: Exception) { _state.update { it.copy(error = e) } }
        _state.update { it.copy(busy = false) }
    }
}
