"""Совместимая точка входа: python bot.py.

Вся логика разнесена по модулям (config, database, booking, auth, api/, handlers/),
а сборка приложения находится в main.py.
"""

from lira_beaty.main import run

if __name__ == "__main__":
    run()
