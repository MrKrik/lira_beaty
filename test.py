"""Демонстрация разбора команды нейросетью.

Запуск: python test.py
        python test.py "Добавь услугу маникюр за 2000"
"""

import sys

from ai_commands import format_parsed, parse_command

if __name__ == "__main__":
    text = " ".join(sys.argv[1:]) or "Выложи кабель за 500 рублей"
    print(format_parsed(parse_command(text)))
