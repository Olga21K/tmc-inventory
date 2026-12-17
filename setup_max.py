"""Настройка токена на сервере через SSH с терминалом."""
import getpass
import http.client
import json
import os
import sys
import tempfile
from pathlib import Path


def main():
    if not sys.stdin.isatty():
        raise SystemExit("Требуется интерактивный терминал SSH.")
    token = getpass.getpass("Вставьте токен MAX и нажмите Enter: ").strip()
    if not token.isascii() or not token.isprintable() or not token:
        raise SystemExit("Проверьте скопированный токен.")
    connection = http.client.HTTPSConnection("platform-api2.max.ru", timeout=15)
    try:
        connection.request("GET", "/me", headers={"Authorization": token})
        response = connection.getresponse()
        if response.status != 200:
            raise SystemExit(f"Проверка MAX не пройдена (HTTP {response.status}).")
        bot = json.load(response)
    finally:
        connection.close()
    if not bot.get("is_bot") or bot.get("username") != "id231105496738_2_bot":
        raise SystemExit("Токен принадлежит другому аккаунту.")
    directory = Path.home() / ".config" / "tmc-inventory"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as secret:
        secret.write(token)
    os.replace(secret.name, directory / "max.token")
    print("Токен проверен и сохранён.")


if __name__ == "__main__":
    main()
