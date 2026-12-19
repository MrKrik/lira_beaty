"""Демонстрация разбора команды нейросетью.

Запуск: python test.py
        python test.py "Добавь услугу маникюр за 2000"
"""

import sys

from lira_beaty.integrations.ai_commands import format_parsed, parse_command


def main() -> None:
    text = " ".join(sys.argv[1:]) or "Выложи кабель за 500 рублей"
    print(format_parsed(parse_command(text)))


if __name__ == "__main__":
    main()
