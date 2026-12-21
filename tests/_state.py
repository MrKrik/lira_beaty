"""Подмена Redis на память процесса в тестах.

Тесты не должны зависеть от запущенного Redis: каждый тест, которому нужно
временное состояние (заявки AI, лимиты входа), явно включает MemoryState.
Отдельные интеграционные тесты Redis запускаются только при заданном
``REDIS_TEST_URL``.
"""

from __future__ import annotations

from lira_beaty.infrastructure import state


def use_memory_state(testcase) -> state.MemoryState:
    """Включает MemoryState на время теста и сбрасывает его после."""
    store = state.MemoryState()
    state.set_state_store(store)
    testcase.addCleanup(state.set_state_store, None)
    return store
