import asyncio
import logging
import os
import shutil
import tempfile

from telethon import TelegramClient, events, Button

API_ID        = int(os.getenv("API_ID", "38427116"))
API_HASH      = os.getenv("API_HASH", "4a2603cca91ad7ee84ec10cce984206b")
BOT_TOKEN     = os.getenv("BOT_TOKEN", "8667368326:AAFL9DtbHCvCGDLw_kfM1Rg3XJk7BRTfkN0")
SESSION_FILE  = os.getenv("SESSION_FILE", "userbot")
SAVEAS_BOT    = "SaveAsBot"
WAIT_TIMEOUT  = 120
BUFFER_DELAY  = 3.0
CHANNEL       = "balenceshop"
CHANNEL_URL   = "https://t.me/balenceshop"

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

userbot = TelegramClient(SESSION_FILE, API_ID, API_HASH)
bot     = TelegramClient("bot_session", API_ID, API_HASH)

pending: dict[int, dict] = {}
timers: dict[int, asyncio.TimerHandle] = {}
processing: set[int] = set()
ADMIN_IDS = {914022105, 6438346836}
users: set[int] = set()  # все пользователи бота
broadcast_waiting: set[int] = set()  # ожидаем текст рассылки



async def is_subscribed(user_id: int) -> bool:
    try:
        perms = await bot.get_permissions(CHANNEL, user_id)
        log.info(f"User {user_id} IS subscribed")
        return True
    except Exception as e:
        log.info(f"User {user_id} NOT subscribed: {type(e).__name__}")
        return False


async def send_subscribe_message(event):
    buttons = [
        [Button.url("📢 Подписаться на канал", CHANNEL_URL)],
        [Button.inline("✅ Я подписался", data="check_sub")],
    ]
    await event.respond(
        "🔒 Для использования бота необходимо подписаться на канал.\n\n"
        "1️⃣ Нажми «Подписаться на канал»\n"
        "2️⃣ Нажми «Я подписался» для проверки",
        buttons=buttons
    )


async def deliver(user_id: int, msg) -> None:
    if not msg.media:
        log.info(f"Skipped text-only msg id={msg.id}")
        return
    try:
        tmp_dir = tempfile.mkdtemp()
        try:
            path = await userbot.download_media(msg, file=tmp_dir)
            if path and os.path.isfile(path):
                await bot.send_file(user_id, path, caption="")
                log.info(f"-> user={user_id} file={os.path.basename(path)}")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    except Exception as e:
        log.error(f"deliver error user={user_id}: {e}", exc_info=True)
        try:
            await bot.send_message(user_id, f"Не удалось доставить файл: {e}")
        except Exception:
            pass


async def flush(origin_id: int) -> None:
    timers.pop(origin_id, None)
    entry = pending.pop(origin_id, None)
    if not entry:
        return
    user_id = entry["user_id"]
    msgs    = entry["msgs"]
    future  = entry["future"]
    log.info(f"flush: {len(msgs)} msg(s) -> user={user_id}")
    for msg in msgs:
        await deliver(user_id, msg)
    if not future.done():
        future.set_result(True)


    if sender and hasattr(sender, "access_hash") and sender.access_hash:
        log.info(f"Cached access_hash for user={user_id}")


@bot.on(events.NewMessage(pattern=r"^/start$"))
async def cmd_start(event):
    user_id = event.chat_id
    sender  = await event.get_sender()

    if not await is_subscribed(user_id):
        await send_subscribe_message(event)
        raise events.StopPropagation

    if user_id == ADMIN_ID:
        buttons = [[Button.inline("📢 Сделать рассылку", data="broadcast")]]
        await event.respond(
            "👋 Привет, админ!\n\n"
            "📌 Отправь ссылку или нажми кнопку для рассылки.",
            buttons=buttons
        )
    else:
        await event.respond(
            "👋 Привет!\n\n"
            "📌 Отправь мне ссылку —\n"
            "и я верну тебе фото или видео 🚀"
        )
    raise events.StopPropagation


@bot.on(events.CallbackQuery(data=b"check_sub"))
async def on_check_sub(event):
    user_id = event.chat_id
    sender  = await event.get_sender()

    if await is_subscribed(user_id):
        await event.edit(
            "✅ Подписка подтверждена!\n\n"
            "📌 Отправь мне ссылку —\n"
            "и я верну тебе фото или видео 🚀"
        )
    else:
        await event.answer(
            "❌ Ты ещё не подписан. Подпишись и попробуй снова.",
            alert=True
        )


@bot.on(events.NewMessage(incoming=True))
async def on_message(event):
    user_id = event.chat_id
    text    = (event.raw_text or "").strip()

    if text.startswith("/"):
        return

    # Сохраняем пользователя
    users.add(user_id)

    # Рассылка: если админ ждёт текст
    if user_id == ADMIN_ID and user_id in broadcast_waiting:
        broadcast_waiting.discard(ADMIN_ID)
        sent_count = 0
        fail_count = 0
        status = await event.reply(f"📤 Отправляю {len(users)} пользователям...")
        for uid in list(users):
            try:
                await bot.send_message(uid, text)
                sent_count += 1
            except Exception as e:
                log.warning(f"Broadcast fail uid={uid}: {e}")
                fail_count += 1
        await status.edit(f"✅ Рассылка завершена!\n📨 Отправлено: {sent_count}\n❌ Ошибок: {fail_count}")
        return

    if not text:
        await event.reply("Отправь ссылку 📨")
        return

    sender = await event.get_sender()

    if not await is_subscribed(user_id):
        await send_subscribe_message(event)
        return

    if user_id in processing:
        await event.reply("⏳ Уже обрабатываю твой запрос, подожди...")
        return

    status = await event.reply("⏳ Обрабатываю запрос…")
    processing.add(user_id)
    loop   = asyncio.get_event_loop()
    future = loop.create_future()

    try:
        sent = await userbot.send_message(SAVEAS_BOT, text)
        log.info(f"Sent to SaveAsBot msg_id={sent.id}, user={user_id}")
        pending[sent.id] = {"user_id": user_id, "future": future, "msgs": []}
        await asyncio.wait_for(future, timeout=WAIT_TIMEOUT)
        try:
            await status.delete()
        except Exception:
            pass

    except asyncio.TimeoutError:
        log.warning(f"Timeout user={user_id}")
        for k in [k for k, v in list(pending.items()) if v["user_id"] == user_id]:
            pending.pop(k, None)
            t = timers.pop(k, None)
            if t:
                t.cancel()
        try:
            await status.delete()
        except Exception:
            pass
        await bot.send_message(user_id, "⚠️ Не удалось получить результат. Попробуй позже.")

    except Exception as e:
        log.error(f"on_message error user={user_id}: {e}", exc_info=True)
        try:
            await status.delete()
        except Exception:
            pass
        await bot.send_message(user_id, f"❌ Внутренняя ошибка: {e}")

    finally:
        processing.discard(user_id)



@bot.on(events.CallbackQuery(data=b"broadcast"))
async def on_broadcast_btn(event):
    if event.chat_id != ADMIN_ID:
        await event.answer("⛔ Нет доступа", alert=True)
        return
    broadcast_waiting.add(ADMIN_ID)
    await event.edit(
        f"✏️ Напиши текст рассылки.\n"
        f"Он будет отправлен всем {len(users)} пользователям.\n\n"
        f"Или напиши /cancel для отмены."
    )


@bot.on(events.NewMessage(pattern=r"^/cancel$"))
async def on_cancel(event):
    if event.chat_id == ADMIN_ID and ADMIN_ID in broadcast_waiting:
        broadcast_waiting.discard(ADMIN_ID)
        await event.respond("❌ Рассылка отменена.")
    raise events.StopPropagation


@bot.on(events.NewMessage(pattern=r"^/broadcast$"))
async def cmd_broadcast(event):
    if event.chat_id != ADMIN_ID:
        return
    broadcast_waiting.add(ADMIN_ID)
    await event.respond(
        f"✏️ Напиши текст рассылки.\n"
        f"Пользователей: {len(users)}\n\n"
        f"Или /cancel для отмены."
    )
    raise events.StopPropagation

@userbot.on(events.NewMessage(incoming=True, from_users=SAVEAS_BOT))
async def on_saveas(event):
    msg = event.message
    log.info(f"SaveAsBot -> msg_id={msg.id}, reply_to={msg.reply_to_msg_id}")

    origin_id = None
    if msg.reply_to_msg_id and msg.reply_to_msg_id in pending:
        origin_id = msg.reply_to_msg_id
    elif pending:
        origin_id = next(iter(pending))
    else:
        log.warning("No pending entry, skip")
        return

    pending[origin_id]["msgs"].append(msg)

    old = timers.pop(origin_id, None)
    if old:
        old.cancel()

    loop = asyncio.get_event_loop()
    handle = loop.call_later(
        BUFFER_DELAY,
        lambda oid=origin_id: asyncio.ensure_future(flush(oid))
    )
    timers[origin_id] = handle


async def main():
    session_path = f"{SESSION_FILE}.session"
    if not os.path.isfile(session_path):
        log.error(f"Файл сессии '{session_path}' не найден!")
        return

    await userbot.start()
    me = await userbot.get_me()
    log.info(f"Userbot OK @{me.username}")

    await bot.start(bot_token=BOT_TOKEN)
    bot_me = await bot.get_me()
    log.info(f"Bot OK @{bot_me.username}")

    log.info("Running.")
    await asyncio.gather(
        userbot.run_until_disconnected(),
        bot.run_until_disconnected(),
    )


if __name__ == "__main__":
    asyncio.run(main())
