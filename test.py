"""Демонстрация разбора команды нейросетью.

Запуск: python test.py
        python test.py "Выложи наушники за 1500"
"""

import sys

from ai_commands import format_parsed, parse_command

if __name__ == "__main__":
    text = " ".join(sys.argv[1:]) or "Выложи кабель за 500 рублей"
    print(format_parsed(parse_command(text)))
