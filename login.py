"""Вход в твой Telegram-аккаунт для автопроверки заданий «Бот».
  python ~/bearstars/login.py       войти
  python ~/bearstars/login.py off   выйти и удалить файл входа
Код и пароль вводи только здесь. Никому не отправляй их и файл owner.json."""
import asyncio, getpass, json, os, sys

import watch


def save(data):
    fd = os.open(watch.FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.chmod(watch.FILE, 0o600)


async def off():
    if not watch.FILE.exists():
        return print("Вход и так не выполнен.")
    client = watch.make_client(json.loads(watch.FILE.read_text()))
    try:
        await client.connect()
        await client.log_out()
        print("Готово: вход завершён, файл удалён.")
    except Exception as e:
        print(f"Файл удалён, но завершить сеанс не вышло ({type(e).__name__}).\n"
              "Заверши его сам: Telegram → Настройки → Устройства → Bear Stars.")
    watch.FILE.unlink(missing_ok=True)


async def login():
    from telethon import errors
    if watch.FILE.exists() and input("Вход уже есть. Войти заново? (да/нет): ").strip().lower() not in ("да", "y", "yes"):
        return
    print("Нужны api_id и api_hash. Возьми их на https://my.telegram.org → API development tools.\n")
    api_id = input("api_id: ").strip()
    api_hash = input("api_hash: ").strip()
    if not api_id.isdigit() or len(api_hash) != 32:
        return print("api_id: только цифры, api_hash: 32 символа. Проверь и запусти ещё раз.")
    data = {"api_id": int(api_id), "api_hash": api_hash}
    client = watch.make_client(data)
    await client.connect()
    try:
        phone = input("Номер телефона, например +79001234567: ").strip()
        await client.send_code_request(phone)
        print("Код пришёл в Telegram, в чат «Telegram».")
        for _ in range(3):
            try:
                await client.sign_in(phone, input("Код: ").strip())
                break
            except errors.PhoneCodeInvalidError:
                print("Код неверный, попробуй ещё раз.")
            except errors.SessionPasswordNeededError:
                for _ in range(3):
                    try:
                        await client.sign_in(password=getpass.getpass("Облачный пароль (при вводе не виден): "))
                        break
                    except errors.PasswordHashInvalidError:
                        print("Пароль неверный, попробуй ещё раз.")
                break
        if not await client.is_user_authorized():
            return print("Войти не получилось. Запусти ещё раз.")
        me = await client.get_me()
        save({**data, "session": client.session.save()})
        print(f"\nГОТОВО. Вошёл как {me.first_name} (ID {me.id}). Бот подхватит вход сам за полминуты.")
    except errors.FloodWaitError as e:
        print(f"Слишком много попыток. Подожди {e.seconds // 60 + 1} мин и запусти ещё раз.")
    except errors.RPCError as e:
        print(f"Telegram отказал: {e}")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    try:
        asyncio.run(off() if sys.argv[1:] == ["off"] else login())
    except (KeyboardInterrupt, EOFError):
        print("\nОтменено.")
