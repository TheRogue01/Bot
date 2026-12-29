"""Uzbek (Latin and Cyrillic), Russian and English texts. Add a language by adding a dict with the same keys.

The Cyrillic Uzbek texts are made from the Latin ones, so only the Latin ones need editing.
"""
import re

LANGS = {"uz": "🇺🇿 O'zbekcha", "uz_cyrl": "🇺🇿 Ўзбекча", "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}

TEXTS: dict[str, dict[str, str]] = {
    "uz": {
        # menu
        "home": (
            "<b>Salom, {name}!</b>\n"
            "Havolani tashlang, qolganini menga qoldiring.\n\n"
            "<blockquote><b>Havola</b> → video, rasm yoki MP3\n"
            "<b>Qo'shiq nomi</b> → to'liq qo'shiq\n"
            "<b>Video yoki ovozli xabar</b> → undagi musiqa</blockquote>\n"
            "TikTok · Instagram · YouTube · X · Pinterest · Facebook · Snapchat · Likee va boshqalar"
        ),
        "b_top": "🔥 Top qo'shiqlar",
        "b_my": "❤️ Mening musiqam",
        "b_settings": "⚙️ Sozlamalar",
        "b_help": "💡 Yordam",
        "b_group": "👥 Guruhga qo'shish",
        "b_share": "🎁 Do'stlarga ulashish",
        "b_back": "‹ Orqaga",
        "share_text": "TikTok, Instagram va YouTube uchun video va musiqa yuklovchi bot",
        "help": (
            "<b>Nimalar qila olaman</b>\n\n"
            "<b>Yuklash</b>\nHavola yuboring. Bir xabarda 5 tagacha havola bo'lishi mumkin.\n\n"
            "<b>Musiqa</b>\nQo'shiq nomini yozing yoki video, audio, ovozli xabar yuboring, qo'shiqni topaman.\n\n"
            "<b>Video ostidagi tugmalar</b>\nMP3, videodagi qo'shiq va dumaloq video.\n\n"
            "<b>Qo'shiq ostidagi tugmalar</b>\nSaqlab qo'yish va effektlar: bass, 8D, sekin, tez, ovozli xabar.\n\n"
            "<b>Guruhda</b>\nMeni guruhga qo'shing, havolalar o'zi videoga aylanadi.\n\n"
            "<b>Istalgan chatda</b>\n<code>@{bot} havola</code>"
        ),
        "settings": (
            "<b>Sozlamalar</b>\n\n"
            "Til: <b>{language}</b>\n"
            "YouTube sifati: <b>{quality}</b>\n\n"
            "Sifatni bir marta tanlasangiz, har safar so'ramayman."
        ),
        "q_ask": "Har safar so'ralsin",
        "b_lang": "🌐 Tilni o'zgartirish",
        "saved_ok": "Saqlandi",
        "lang_choose": "<b>Tilni tanlang</b>",
        "group_hello": (
            "<b>Salom!</b> Bu guruhga TikTok, Instagram, YouTube va boshqa havolalarni tashlang, "
            "men ularni videoga aylantiraman."
        ),
        # downloading
        "downloading": "<b>Yuklanmoqda</b> · {platform}",
        "uploading": "<b>Yuborilmoqda</b> · {platform}",
        "queued": "<b>Navbatda</b> · {platform}\nOldingi yuklash tugashi bilan boshlayman.",
        "checking": "Sifatlar tekshirilmoqda...",
        "choose_quality": "Sifatni tanlang:",
        "caption": "@{bot} orqali yuklandi",
        "too_big": "Bu fayl juda katta. Men {mb} MB gacha yubora olaman.",
        "failed": "Hozir yuklab bo'lmadi. Birozdan keyin qayta urinib ko'ring.",
        "err_private": "Bu yopiq sahifadagi post, shuning uchun uni ocha olmayman.",
        "err_restricted": "Bu postni hamma ham ko'ra olmaydi: egasi yoki sayt uni ayrim odamlarga cheklab qo'ygan. Shuning uchun uni yuklay olmayman.",
        "err_live": "Bu jonli efir. U tugab, video bo'lib chiqqandan keyin yuboring.",
        "err_gone": "Bu post topilmadi. U o'chirilgan yoki havola noto'g'ri bo'lishi mumkin.",
        "err_age": "Bu videoga yosh cheklovi qo'yilgan, shuning uchun uni yuklab bo'lmaydi.",
        "err_restricted": "Bu postni hamma ham ko'ra olmaydi: egasi yoki sayt uni cheklagan, shuning uchun uni ocha olmayman.",
        "err_live": "Bu jonli efir. U tugab, yozuvi chiqqach, havolani qayta yuboring.",
        "retry_btn": "🔄 Qayta urinish",
        "unsupported": "Bu saytdan hali yuklay olmayman. Qaysi saytlar ishlashini /help orqali ko'ring.",
        "slow_down": "Biroz sekinroq. Bir necha soniyadan keyin qayta yuboring.",
        "busy": "Navbatingiz to'ldi. Oldingi yuklashlar tugasin, keyin yana yuboring.",
        "old_message": "Bu xabar eskirgan. Havolani yoki qo'shiq nomini qayta yuboring.",
        # buttons under files
        "audio_btn": "🎵 MP3",
        "music_btn": "🔎 Musiqani topish",
        "round_btn": "⭕ Dumaloq video",
        "save_btn": "❤️ Saqlash",
        "fx_btn": "🎛 Effektlar",
        "fx_bass": "🔊 Bass",
        "fx_8d": "🎧 8D",
        "fx_slow": "🌙 Sekin",
        "fx_fast": "⚡ Tez",
        "fx_voice": "🎤 Ovozli xabar",
        "fx_working": "Tayyorlanmoqda...",
        "fx_failed": "Buni tayyorlab bo'lmadi. Qayta urinib ko'ring.",
        # music
        "searching": "Qidirilmoqda...",
        "recognizing": "Tinglayapman...",
        "music_not_found": "Bu yerda qo'shiqni taniy olmadim. Musiqasi aniqroq eshitiladigan qismini yuborib ko'ring.",
        "music_found": "<b>{song}</b>",
        "no_results": "Hech narsa topilmadi. Ijrochi va qo'shiq nomini birga yozib ko'ring.",
        "results": "<b>{query}</b>",
        "pick_number": "Raqamni bosing, qo'shiqni yuboraman.",
        "top_title": "<b>Top qo'shiqlar</b> · {place}",
        "top_failed": "Top ro'yxat hozir ochilmadi. Birozdan keyin qayta urinib ko'ring.",
        "world": "🌍 Dunyo",
        "my_title": "<b>Mening musiqam</b> · {n}",
        "my_empty": (
            "<b>Mening musiqam</b>\n\n"
            "Hozircha bo'sh. Istalgan qo'shiq ostidagi «❤️ Saqlash» tugmasini bosing, u shu yerda turadi."
        ),
        "my_added": "Musiqangizga qo'shildi ❤️",
        "my_already": "Bu qo'shiq allaqachon saqlangan",
        "my_full": "Ro'yxat to'ldi ({n} ta). Avval bir nechtasini o'chiring.",
        "my_edit": "🗑 O'chirish",
        "my_done": "✓ Tayyor",
        "my_pick_delete": "O'chirmoqchi bo'lgan qo'shiq raqamini bosing.",
        "my_removed": "O'chirildi",
        # required channels
        "sub_required": "<b>Bir qadam qoldi</b>\n\nQuyidagi kanallarga qo'shiling va «Tekshirish» tugmasini bosing. Bot bepul bo'lib qoladi.",
        "sub_check": "✅ Tekshirish",
        "sub_ok": "<b>Rahmat, hammasi tayyor!</b>\nEndi havola yoki qo'shiq nomini yuboring.",
        "sub_still": "Siz hali barcha kanallarga qo'shilmagansiz.",
        "join": "➕ {title}",
        # inline mode
        "inline_hint": "Havola yuboring",
        "inline_download": "Yuklab olish",
        "inline_open_bot": "Botni ochish",
        "inline_sub": "Avval kanallarga qo'shiling",
    },
    "ru": {
        "home": (
            "<b>Привет, {name}!</b>\n"
            "Киньте ссылку, остальное сделаю я.\n\n"
            "<blockquote><b>Ссылка</b> → видео, фото или MP3\n"
            "<b>Название песни</b> → песня целиком\n"
            "<b>Видео или голосовое</b> → музыка из него</blockquote>\n"
            "TikTok · Instagram · YouTube · X · Pinterest · Facebook · Snapchat · Likee и другие"
        ),
        "b_top": "🔥 Топ песен",
        "b_my": "❤️ Моя музыка",
        "b_settings": "⚙️ Настройки",
        "b_help": "💡 Помощь",
        "b_group": "👥 Добавить в группу",
        "b_share": "🎁 Поделиться с друзьями",
        "b_back": "‹ Назад",
        "share_text": "Бот скачивает видео и музыку из TikTok, Instagram и YouTube",
        "help": (
            "<b>Что я умею</b>\n\n"
            "<b>Скачивать</b>\nОтправьте ссылку. В одном сообщении может быть до 5 ссылок.\n\n"
            "<b>Музыка</b>\nНапишите название песни или отправьте видео, аудио, голосовое, и я найду песню.\n\n"
            "<b>Кнопки под видео</b>\nMP3, песня из видео и видеокружок.\n\n"
            "<b>Кнопки под песней</b>\nСохранить и эффекты: бас, 8D, медленно, быстро, голосовое.\n\n"
            "<b>В группе</b>\nДобавьте меня, и ссылки сами станут видео.\n\n"
            "<b>В любом чате</b>\n<code>@{bot} ссылка</code>"
        ),
        "settings": (
            "<b>Настройки</b>\n\n"
            "Язык: <b>{language}</b>\n"
            "Качество YouTube: <b>{quality}</b>\n\n"
            "Выберите качество один раз, и я не буду спрашивать."
        ),
        "q_ask": "Спрашивать каждый раз",
        "b_lang": "🌐 Сменить язык",
        "saved_ok": "Сохранено",
        "lang_choose": "<b>Выберите язык</b>",
        "group_hello": (
            "<b>Привет!</b> Кидайте сюда ссылки из TikTok, Instagram, YouTube и других сервисов, "
            "а я превращу их в видео."
        ),
        "downloading": "<b>Скачиваю</b> · {platform}",
        "uploading": "<b>Отправляю</b> · {platform}",
        "queued": "<b>В очереди</b> · {platform}\nНачну, как только закончится предыдущая загрузка.",
        "checking": "Проверяю качество...",
        "choose_quality": "Выберите качество:",
        "caption": "Скачано через @{bot}",
        "too_big": "Файл слишком большой. Я могу отправить до {mb} МБ.",
        "failed": "Сейчас скачать не получилось. Попробуйте ещё раз чуть позже.",
        "err_private": "Это публикация из закрытого аккаунта, поэтому я не могу её открыть.",
        "err_restricted": "Эту публикацию видят не все: автор или сайт ограничил доступ. Поэтому я не могу её скачать.",
        "err_live": "Это прямой эфир. Отправьте ссылку, когда он закончится и появится запись.",
        "err_gone": "Публикация не найдена. Возможно, её удалили или в ссылке ошибка.",
        "err_age": "У этого видео возрастное ограничение, поэтому скачать его нельзя.",
        "err_restricted": "Эту публикацию видят не все: автор или сайт ограничил доступ, поэтому я не могу её открыть.",
        "err_live": "Это прямой эфир. Отправьте ссылку снова, когда он закончится и появится запись.",
        "retry_btn": "🔄 Попробовать снова",
        "unsupported": "С этого сайта я пока не скачиваю. Список сервисов есть в /help.",
        "slow_down": "Чуть медленнее. Отправьте ещё раз через пару секунд.",
        "busy": "Ваша очередь заполнена. Дождитесь загрузок и отправьте снова.",
        "old_message": "Это сообщение устарело. Отправьте ссылку или название песни ещё раз.",
        "audio_btn": "🎵 MP3",
        "music_btn": "🔎 Найти музыку",
        "round_btn": "⭕ Кружок",
        "save_btn": "❤️ Сохранить",
        "fx_btn": "🎛 Эффекты",
        "fx_bass": "🔊 Бас",
        "fx_8d": "🎧 8D",
        "fx_slow": "🌙 Медленно",
        "fx_fast": "⚡ Быстро",
        "fx_voice": "🎤 Голосовое",
        "fx_working": "Готовлю...",
        "fx_failed": "Не получилось. Попробуйте ещё раз.",
        "searching": "Ищу...",
        "recognizing": "Слушаю...",
        "music_not_found": "Не узнал песню. Попробуйте отправить отрывок, где музыку лучше слышно.",
        "music_found": "<b>{song}</b>",
        "no_results": "Ничего не нашлось. Напишите исполнителя вместе с названием.",
        "results": "<b>{query}</b>",
        "pick_number": "Нажмите номер, и я пришлю песню.",
        "top_title": "<b>Топ песен</b> · {place}",
        "top_failed": "Топ сейчас не открылся. Попробуйте чуть позже.",
        "world": "🌍 Мир",
        "my_title": "<b>Моя музыка</b> · {n}",
        "my_empty": (
            "<b>Моя музыка</b>\n\n"
            "Пока пусто. Нажмите «❤️ Сохранить» под любой песней, и она появится здесь."
        ),
        "my_added": "Добавлено в вашу музыку ❤️",
        "my_already": "Эта песня уже сохранена",
        "my_full": "Список заполнен ({n}). Сначала удалите несколько песен.",
        "my_edit": "🗑 Удалить",
        "my_done": "✓ Готово",
        "my_pick_delete": "Нажмите номер песни, которую нужно удалить.",
        "my_removed": "Удалено",
        "sub_required": "<b>Остался один шаг</b>\n\nПодпишитесь на каналы ниже и нажмите «Проверить». Бот останется бесплатным.",
        "sub_check": "✅ Проверить",
        "sub_ok": "<b>Спасибо, всё готово!</b>\nОтправьте ссылку или название песни.",
        "sub_still": "Вы ещё не подписались на все каналы.",
        "join": "➕ {title}",
        "inline_hint": "Отправьте ссылку",
        "inline_download": "Скачать",
        "inline_open_bot": "Открыть бота",
        "inline_sub": "Сначала подпишитесь на каналы",
    },
    "en": {
        "home": (
            "<b>Hi, {name}!</b>\n"
            "Drop a link and leave the rest to me.\n\n"
            "<blockquote><b>A link</b> → video, photo or MP3\n"
            "<b>A song name</b> → the full song\n"
            "<b>A video or voice message</b> → the music in it</blockquote>\n"
            "TikTok · Instagram · YouTube · X · Pinterest · Facebook · Snapchat · Likee and more"
        ),
        "b_top": "🔥 Top songs",
        "b_my": "❤️ My music",
        "b_settings": "⚙️ Settings",
        "b_help": "💡 Help",
        "b_group": "👥 Add to a group",
        "b_share": "🎁 Share with friends",
        "b_back": "‹ Back",
        "share_text": "A bot that saves videos and music from TikTok, Instagram and YouTube",
        "help": (
            "<b>What I can do</b>\n\n"
            "<b>Download</b>\nSend a link. One message can hold up to 5 links.\n\n"
            "<b>Music</b>\nType a song name, or send a video, audio or voice message and I'll find the song.\n\n"
            "<b>Buttons under a video</b>\nMP3, the song in the video, and a round video.\n\n"
            "<b>Buttons under a song</b>\nSave it, or add an effect: bass, 8D, slowed, sped up, voice message.\n\n"
            "<b>In groups</b>\nAdd me, and shared links turn into videos.\n\n"
            "<b>In any chat</b>\n<code>@{bot} link</code>"
        ),
        "settings": (
            "<b>Settings</b>\n\n"
            "Language: <b>{language}</b>\n"
            "YouTube quality: <b>{quality}</b>\n\n"
            "Pick a quality once and I'll stop asking."
        ),
        "q_ask": "Ask every time",
        "b_lang": "🌐 Change language",
        "saved_ok": "Saved",
        "lang_choose": "<b>Choose a language</b>",
        "group_hello": (
            "<b>Hi!</b> Drop links from TikTok, Instagram, YouTube and other sites here, "
            "and I'll turn them into videos."
        ),
        "downloading": "<b>Downloading</b> · {platform}",
        "uploading": "<b>Sending</b> · {platform}",
        "queued": "<b>In the queue</b> · {platform}\nI'll start as soon as your previous download finishes.",
        "checking": "Checking qualities...",
        "choose_quality": "Choose a quality:",
        "caption": "Downloaded via @{bot}",
        "too_big": "That file is too big. I can send up to {mb} MB.",
        "failed": "I couldn't download it right now. Please try again a little later.",
        "err_private": "This post is from a private account, so I can't open it.",
        "err_restricted": "Not everyone can see this post, because its owner or the site limits who can view it. That's why I can't download it.",
        "err_live": "This is a live stream. Send it again once it has ended and the recording is up.",
        "err_gone": "I couldn't find this post. It may have been deleted, or the link may be wrong.",
        "err_age": "This video is age-restricted, so I can't download it.",
        "err_restricted": "Not everyone can see this post: its owner or the site limits access, so I can't open it.",
        "err_live": "This is a live stream. Send the link again once it has ended and the recording is up.",
        "retry_btn": "🔄 Try again",
        "unsupported": "I can't download from this site yet. See /help for what works.",
        "slow_down": "A little slower, please. Send it again in a few seconds.",
        "busy": "Your queue is full. Let the current downloads finish, then send it again.",
        "old_message": "This message is too old. Please send the link or song name again.",
        "audio_btn": "🎵 MP3",
        "music_btn": "🔎 Find music",
        "round_btn": "⭕ Round video",
        "save_btn": "❤️ Save",
        "fx_btn": "🎛 Effects",
        "fx_bass": "🔊 Bass",
        "fx_8d": "🎧 8D",
        "fx_slow": "🌙 Slowed",
        "fx_fast": "⚡ Sped up",
        "fx_voice": "🎤 Voice message",
        "fx_working": "Working on it...",
        "fx_failed": "That didn't work. Please try again.",
        "searching": "Searching...",
        "recognizing": "Listening...",
        "music_not_found": "I couldn't recognize a song here. Try a part where the music is clearer.",
        "music_found": "<b>{song}</b>",
        "no_results": "Nothing found. Try the artist and the song name together.",
        "results": "<b>{query}</b>",
        "pick_number": "Tap a number and I'll send the song.",
        "top_title": "<b>Top songs</b> · {place}",
        "top_failed": "The chart didn't open just now. Please try again a little later.",
        "world": "🌍 World",
        "my_title": "<b>My music</b> · {n}",
        "my_empty": (
            "<b>My music</b>\n\n"
            "Nothing here yet. Tap «❤️ Save» under any song and it will wait for you here."
        ),
        "my_added": "Added to your music ❤️",
        "my_already": "You've already saved this song",
        "my_full": "Your list is full ({n}). Remove a few songs first.",
        "my_edit": "🗑 Remove",
        "my_done": "✓ Done",
        "my_pick_delete": "Tap the number of the song to remove.",
        "my_removed": "Removed",
        "sub_required": "<b>One step left</b>\n\nJoin the channels below, then tap «Check». The bot stays free.",
        "sub_check": "✅ Check",
        "sub_ok": "<b>Thank you, you're all set!</b>\nNow send a link or a song name.",
        "sub_still": "You haven't joined all the channels yet.",
        "join": "➕ {title}",
        "inline_hint": "Send a link",
        "inline_download": "Download",
        "inline_open_bot": "Open the bot",
        "inline_sub": "Join the channels first",
    },
}

# ---------- Cyrillic Uzbek ----------

# Kept in Latin: HTML tags, {fields}, @names, /commands and names of sites and formats.
_KEEP = re.compile(
    r"(<[^>]+>|\{\w+\}|@\w+|/\w+|\b(?:TikTok|Instagram|YouTube|X|Pinterest|Facebook|Snapchat|Likee|MP3|MB|8D)\b)"
)
_PAIRS = {"o'": "ў", "g'": "ғ", "sh": "ш", "ch": "ч", "ya": "я", "yu": "ю", "yo": "ё", "ye": "е"}
_SINGLE = dict(zip("abdefghijklmnopqrstuvxyz'", "абдефгҳижклмнопқрстувхйзъ"))
_LETTERS = re.compile(r"yo'|o'|g'|sh|ch|ya|yu|yo|ye|\be|[a-z']", re.IGNORECASE)


def to_cyrillic(text: str) -> str:
    def letter(m: re.Match) -> str:
        src = m.group(0)
        low = src.lower()
        if low == "yo'":
            out = "йў"
        elif low == "e":
            out = "э" if m.start() == 0 or not m.string[m.start() - 1].isalpha() else "е"
        else:
            out = _PAIRS.get(low) or _SINGLE.get(low, src)
        return out[0].upper() + out[1:] if src[0].isupper() else out

    parts = _KEEP.split(text)
    return "".join(p if i % 2 else _LETTERS.sub(letter, p) for i, p in enumerate(parts))


TEXTS["uz_cyrl"] = {key: to_cyrillic(value) for key, value in TEXTS["uz"].items()}


def pick_lang(stored: str | None, telegram_code: str | None, default: str) -> str:
    if stored in TEXTS:
        return stored
    code = (telegram_code or "").split("-")[0].lower()
    if code in TEXTS:
        return code
    return default if default in TEXTS else "en"


def t(lang: str, key: str, **kw) -> str:
    text = TEXTS.get(lang, TEXTS["en"]).get(key) or TEXTS["en"][key]
    return text.format(**kw) if kw else text
