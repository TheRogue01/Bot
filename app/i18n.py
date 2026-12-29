"""Uzbek, Russian and English texts. Add a language by adding a dict with the same keys."""

LANGS = {"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}

TEXTS: dict[str, dict[str, str]] = {
    "uz": {
        "start": (
            "👋 Salom, <b>{name}</b>!\n\n"
            "Menga TikTok, Instagram, YouTube, X, Pinterest, Facebook, Snapchat yoki Likee "
            "havolasini yuboring, men videoni yuklab beraman.\n\n"
            "🎵 Qo'shiq nomini yozing, men uni topib beraman."
        ),
        "help": (
            "<b>Qanday foydalanish:</b>\n"
            "• Video havolasini yuboring, video keladi\n"
            "• Video ostidagi «🎵 MP3» tugmasi faqat audioni yuboradi\n"
            "• «🔎 Musiqani topish» tugmasi videodagi qo'shiqni topadi\n"
            "• Video, audio yoki ovozli xabar yuboring, undagi qo'shiqni topaman\n"
            "• Qo'shiq nomini yozing, ro'yxatdan tanlang\n"
            "• Guruhga qo'shing: havolalar avtomatik videoga aylanadi\n"
            "• Istalgan chatda: <code>@{bot} havola</code>\n\n"
            "/lang tilni o'zgartirish"
        ),
        "downloading": "⏳ Yuklanmoqda...",
        "searching": "🔎 Qidirilmoqda...",
        "too_big": "😔 Fayl juda katta (cheklov {mb} MB).",
        "failed": "😔 Yuklab bo'lmadi. Havola to'g'ri va ochiq ekanini tekshiring.",
        "unsupported": "🤔 Bu havola qo'llab-quvvatlanmaydi.",
        "sub_required": "📢 Botdan foydalanish uchun quyidagi kanallarga obuna bo'ling, so'ng «✅ Tekshirish» tugmasini bosing.",
        "sub_check": "✅ Tekshirish",
        "sub_ok": "✅ Rahmat! Endi havola yuborishingiz mumkin.",
        "sub_still": "❗ Siz hali barcha kanallarga obuna bo'lmagansiz.",
        "join": "➕ {title}",
        "audio_btn": "🎵 MP3",
        "music_btn": "🔎 Musiqani topish",
        "checking": "⏳ Sifatlar tekshirilmoqda...",
        "choose_quality": "Sifatni tanlang:",
        "recognizing": "🎧 Musiqa aniqlanmoqda...",
        "music_not_found": "😔 Bu yerda qo'shiq topilmadi.",
        "music_found": "🎵 Topildi: <b>{song}</b>",
        "no_results": "😔 Hech narsa topilmadi.",
        "results": "🎵 <b>{query}</b> bo'yicha natijalar:",
        "lang_choose": "Tilni tanlang:",
        "lang_set": "✅ Til o'zgartirildi.",
        "slow_down": "⏱ Biroz kuting va qayta urinib ko'ring.",
        "busy": "⏳ Oldingi yuklash hali tugamadi.",
        "caption": "📥 @{bot} orqali yuklandi",
        "inline_hint": "Havola yuboring",
        "inline_download": "📥 Yuklab olish",
        "inline_open_bot": "Botni ochish",
        "inline_sub": "📢 Avval kanallarga obuna bo'ling",
    },
    "ru": {
        "start": (
            "👋 Привет, <b>{name}</b>!\n\n"
            "Отправьте мне ссылку из TikTok, Instagram, YouTube, X, Pinterest, Facebook, Snapchat "
            "или Likee, и я скачаю видео.\n\n"
            "🎵 Напишите название песни, и я её найду."
        ),
        "help": (
            "<b>Как пользоваться:</b>\n"
            "• Отправьте ссылку на видео и получите видео\n"
            "• Кнопка «🎵 MP3» под видео пришлёт только звук\n"
            "• Кнопка «🔎 Найти музыку» найдёт песню из видео\n"
            "• Отправьте видео, аудио или голосовое, и я найду песню\n"
            "• Напишите название песни и выберите из списка\n"
            "• Добавьте в группу: ссылки сами превратятся в видео\n"
            "• В любом чате: <code>@{bot} ссылка</code>\n\n"
            "/lang сменить язык"
        ),
        "downloading": "⏳ Скачиваю...",
        "searching": "🔎 Ищу...",
        "too_big": "😔 Файл слишком большой (лимит {mb} МБ).",
        "failed": "😔 Не удалось скачать. Проверьте, что ссылка верная и публикация открыта.",
        "unsupported": "🤔 Эта ссылка не поддерживается.",
        "sub_required": "📢 Чтобы пользоваться ботом, подпишитесь на каналы ниже и нажмите «✅ Проверить».",
        "sub_check": "✅ Проверить",
        "sub_ok": "✅ Спасибо! Теперь можно отправлять ссылки.",
        "sub_still": "❗ Вы ещё не подписались на все каналы.",
        "join": "➕ {title}",
        "audio_btn": "🎵 MP3",
        "music_btn": "🔎 Найти музыку",
        "checking": "⏳ Проверяю качество...",
        "choose_quality": "Выберите качество:",
        "recognizing": "🎧 Определяю музыку...",
        "music_not_found": "😔 Не удалось найти здесь песню.",
        "music_found": "🎵 Нашёл: <b>{song}</b>",
        "no_results": "😔 Ничего не найдено.",
        "results": "🎵 Результаты по запросу <b>{query}</b>:",
        "lang_choose": "Выберите язык:",
        "lang_set": "✅ Язык изменён.",
        "slow_down": "⏱ Подождите немного и попробуйте снова.",
        "busy": "⏳ Предыдущая загрузка ещё не закончилась.",
        "caption": "📥 Скачано через @{bot}",
        "inline_hint": "Отправьте ссылку",
        "inline_download": "📥 Скачать",
        "inline_open_bot": "Открыть бота",
        "inline_sub": "📢 Сначала подпишитесь на каналы",
    },
    "en": {
        "start": (
            "👋 Hi, <b>{name}</b>!\n\n"
            "Send me a link from TikTok, Instagram, YouTube, X, Pinterest, Facebook, Snapchat "
            "or Likee and I'll download the video.\n\n"
            "🎵 Type a song name and I'll find it."
        ),
        "help": (
            "<b>How to use:</b>\n"
            "• Send a video link to get the video\n"
            "• The «🎵 MP3» button under a video sends the audio only\n"
            "• The «🔎 Find music» button finds the song in a video\n"
            "• Send a video, audio or voice message and I'll find its song\n"
            "• Type a song name and pick from the list\n"
            "• Add me to a group: shared links turn into videos\n"
            "• In any chat: <code>@{bot} link</code>\n\n"
            "/lang change language"
        ),
        "downloading": "⏳ Downloading...",
        "searching": "🔎 Searching...",
        "too_big": "😔 The file is too big (limit {mb} MB).",
        "failed": "😔 Couldn't download it. Check that the link is correct and the post is public.",
        "unsupported": "🤔 This link isn't supported.",
        "sub_required": "📢 To use the bot, join the channels below, then tap «✅ Check».",
        "sub_check": "✅ Check",
        "sub_ok": "✅ Thanks! You can send links now.",
        "sub_still": "❗ You haven't joined all the channels yet.",
        "join": "➕ {title}",
        "audio_btn": "🎵 MP3",
        "music_btn": "🔎 Find music",
        "checking": "⏳ Checking qualities...",
        "choose_quality": "Choose a quality:",
        "recognizing": "🎧 Recognizing the music...",
        "music_not_found": "😔 Couldn't find a song in this.",
        "music_found": "🎵 Found: <b>{song}</b>",
        "no_results": "😔 Nothing found.",
        "results": "🎵 Results for <b>{query}</b>:",
        "lang_choose": "Choose a language:",
        "lang_set": "✅ Language changed.",
        "slow_down": "⏱ Please wait a moment and try again.",
        "busy": "⏳ Your previous download is still running.",
        "caption": "📥 Downloaded via @{bot}",
        "inline_hint": "Send a link",
        "inline_download": "📥 Download",
        "inline_open_bot": "Open the bot",
        "inline_sub": "📢 Join the channels first",
    },
}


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
